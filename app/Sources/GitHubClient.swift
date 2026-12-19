import Foundation
import os

/// GitHub Actions: anything that deploys from CI (Convex, Fly, a `wrangler deploy` step) shows up as a workflow run.
/// Each repo is its own "team" so a building repo can be polled every 5s without re-asking for the rest.
/// Discovery lists repos only; runs are fetched just for picked repos (one call each), since a token can see hundreds.
/// A row is a commit, not a run: CI + Lint + Deploy on one push is one deploy, building until all finish.
// ponytail: no ETag/If-None-Match caching. 5,000 requests/hour covers ~80 picked repos at 60s; add it past that.
struct GitHubClient: ProviderClient {
    let token: String

    /// Default branches learned on discovery. Runs don't carry it, and the first refresh of every launch is a full one.
    private static let defaultBranches = OSAllocatedUnfairLock<[String: String]>(initialState: [:])

    /// Last good pending_deployments read per token and waiting run, with the run's updated_at and when it was read.
    // ponytail: never pruned; it gains one entry per held run, a few a month at most.
    private static let pendingReads = OSAllocatedUnfairLock<[String: (updated: String?, readAt: Date, pending: Pending)]>(initialState: [:])

    /// Jobs reads for failed runs, per repo, run and attempt. A finished attempt never changes, so a good read is kept
    /// for the session; a failed one (403, 404, network, rate limit) is retried no sooner than 10 minutes later.
    // ponytail: never pruned; one entry per failed attempt, gone on relaunch.
    fileprivate static let failureReads = OSAllocatedUnfairLock<[String: FailureRead]>(initialState: [:])
    fileprivate enum FailureRead { case read(String?), failed(Date) }

    func projects(account: Account, teams: Set<String>, discover: Bool) async throws -> (projects: [Project], unreachable: [TeamRef], rateLimited: Bool) {
        var repos: [Repo]
        if discover {
            repos = []
            for page in 1...3 { // 300 most recently pushed is plenty for a picker
                let batch: [Repo] = try await get("/user/repos", ["per_page": "100", "sort": "pushed", "page": String(page)])
                repos += batch.filter { !$0.archived }
                if batch.count < 100 { break }
            }
            let listed = repos
            Self.defaultBranches.withLock { known in
                for repo in listed { known[repo.full_name] = repo.default_branch }
            }
            // A picked repo past the 300 most recent stays picked and polled.
            repos += teams.subtracting(repos.map(\.full_name)).map { Repo(stub: $0) }
        } else {
            // Polling: only picked repos, rebuilt from ids ("owner/name") without a listing call.
            repos = teams.map { Repo(stub: $0) }
        }

        let wanted = repos.filter { teams.contains($0.full_name) }
        let results = await withTaskGroup(of: (repo: String, runs: [Run]?, pending: [Int: Pending], failures: [Int: String], error: Error?).self) { group in
            for repo in wanted {
                group.addTask {
                    do {
                        let r: RunsResponse = try await get("/repos/\(repo.full_name)/actions/runs", ["per_page": "20"])
                        // What each waiting run waits on: one more call per run, newest 3 only. A failed read (old
                        // token, rate limit, network) only costs the detail; the run still shows as waiting.
                        var pending: [Int: Pending] = [:]
                        // A run that hasn't changed since the last good read keeps it, so the 5s pass for a build in
                        // the same repo doesn't re-ask every time.
                        for run in r.workflow_runs.filter({ $0.status == "waiting" && $0.isDeploy }).prefix(3) {
                            // Per token: "you can approve" depends on whose token asked.
                            let key = "\(token.hashValue):\(run.id)"
                            if let known = Self.pendingReads.withLock({ $0[key] }), known.updated == run.updated_at,
                               Date.now.timeIntervalSince(known.readAt) < 600 { // reviewers can change without touching the run
                                pending[run.id] = known.pending
                                continue
                            }
                            guard let list: [PendingDeployment] = try? await get("/repos/\(repo.full_name)/actions/runs/\(run.id)/pending_deployments", [:]),
                                  let found = Pending(list) else { continue }
                            pending[run.id] = found
                            Self.pendingReads.withLock { $0[key] = (run.updated_at, .now, found) }
                        }
                        let failures = await Self.failureSummaries(repo: repo.full_name, runs: r.workflow_runs) {
                            try await get($0, ["per_page": "100"])
                        }
                        return (repo.full_name, r.workflow_runs, pending, failures, nil)
                    } catch {
                        return (repo.full_name, nil, [:], [:], error)
                    }
                }
            }
            return await group.reduce(into: []) { $0.append($1) }
        }
        let runs = Dictionary(results.compactMap { r in r.runs.map { (r.repo, $0) } }, uniquingKeysWith: { a, _ in a })
        let pending = results.reduce(into: [Int: Pending]()) { $0.merge($1.pending) { a, _ in a } }
        let failures = results.reduce(into: [Int: String]()) { $0.merge($1.failures) { a, _ in a } }
        let failed = results.filter { $0.error != nil }
        let rateLimit = failed.first { ($0.error as? AppError)?.isRateLimit == true }?.error
        if !wanted.isEmpty, failed.count == wanted.count, !discover, let error = rateLimit ?? failed.first?.error { throw error }

        // Repos that failed to load runs keep their last-known runs in the Store; leave them out here.
        let projects = repos
            .filter { !failed.map(\.repo).contains($0.full_name) }
            .map { $0.project(runs: runs[$0.full_name] ?? [], pending: pending, failures: failures, account: account) }
        return (projects, failed.map { TeamRef(id: $0.repo, name: $0.repo) }, rateLimit != nil)
    }

    func suggestedLabel() async throws -> String {
        let me: User = try await get("/user", [:])
        return me.login
    }

    /// From the expiry header on the calls this token already made (getJSON notes it). No call of its own.
    func tokenExpiry(teams: [String]) async -> Date?? { TokenExpiry.seenGitHub(token) }

    /// Why each recent failed deploy run failed, by run id: its attempt's first failed job and step. One read per
    /// attempt, newest 3 failed runs from the last 7 days. A failed read only costs the detail: the run still shows
    /// as failed, and the repo isn't marked unreachable or rate limited for it.
    fileprivate static func failureSummaries(repo: String, runs: [Run], now: Date = .now,
                                             read: (String) async throws -> JobsResponse) async -> [Int: String] {
        var summaries: [Int: String] = [:]
        let candidates = runs.filter {
            // startup_failure has no jobs: it keeps "Could not start".
            $0.isDeploy && $0.status == "completed" && ["failure", "timed_out"].contains($0.conclusion ?? "")
                && now.timeIntervalSince($0.created) < 7 * 86_400
        }
        // Newest by when the attempt ran: a re-run keeps its original created_at in the API order.
        for run in candidates.sorted(by: { $0.created > $1.created }).prefix(3) {
            let attempt = run.run_attempt ?? 1
            let key = "\(repo):\(run.id):\(attempt)"
            switch failureReads.withLock({ $0[key] }) {
            case .read(let summary):
                summaries[run.id] = summary
                continue
            case .failed(let at) where now.timeIntervalSince(at) < 600:
                continue
            default: break
            }
            do {
                let summary = try await read("/repos/\(repo)/actions/runs/\(run.id)/attempts/\(attempt)/jobs").summary
                summaries[run.id] = summary
                failureReads.withLock { $0[key] = .read(summary) }
            } catch {
                // Another account may have read it already; don't trade a good read for a failure.
                failureReads.withLock { if case .read = $0[key] {} else { $0[key] = .failed(now) } }
            }
        }
        return summaries
    }

    private func get<T: Decodable>(_ path: String, _ query: [String: String]) async throws -> T {
        try await getJSON("https://api.github.com", path, query, token: token, provider: .github)
    }

    fileprivate static func defaultBranch(_ repo: String) -> String? {
        defaultBranches.withLock { $0[repo] }
    }
}

// MARK: - Wire format

private struct User: Decodable {
    let login: String
}

private struct Repo: Decodable {
    let full_name: String
    let default_branch: String?
    let pushed_at: String?
    let archived: Bool

    init(stub fullName: String) {
        full_name = fullName
        default_branch = GitHubClient.defaultBranch(fullName)
        pushed_at = nil
        archived = false
    }

    var owner: String { String(full_name.split(separator: "/").first ?? "") }
    var name: String { String(full_name.split(separator: "/").last ?? "") }

    func project(runs: [Run], pending: [Int: Pending] = [:], failures: [Int: String] = [:], account: Account) -> Project {
        let projectID = "gh:\(full_name)"
        let deploys = Dictionary(grouping: runs.filter(\.isDeploy), by: { $0.head_sha ?? String($0.id) })
            .map { sha, runs in Run.deploy(sha: sha, runs: runs, pending: pending, failures: failures, projectID: projectID, repo: self, account: account) }
            .sorted { $0.createdAt > $1.createdAt }
        return Project(
            id: projectID, name: name, accountID: account.id,
            teamID: full_name, team: owner, groupID: owner,
            activity: pushed_at.flatMap { try? Date($0, strategy: .iso8601) },
            latest: deploys
        )
    }
}

private struct RunsResponse: Decodable {
    let workflow_runs: [Run]
}

private struct Run: Decodable {
    let id: Int
    let name: String?
    let head_branch: String?
    let head_sha: String?
    let event: String?
    let status: String?
    let conclusion: String?
    let run_attempt: Int?
    let created_at: String?
    let run_started_at: String?
    let updated_at: String?
    let html_url: String?
    let head_commit: Commit?
    struct Commit: Decodable { let message: String? }

    /// Cron jobs, Dependabot and CodeQL aren't deploys; a failing nightly shouldn't turn the menu red.
    var isDeploy: Bool { !["schedule", "dynamic"].contains(event ?? "") }

    var state: DeployState {
        switch (status, conclusion) {
        case ("completed", "success"): .ready
        case ("completed", "failure"), ("completed", "timed_out"), ("completed", "startup_failure"): .failed
        case ("completed", _): .canceled // cancelled, skipped, neutral, stale, action_required
        case ("waiting", _): .waiting // an environment rule holds a job: reviewers, a wait timer, a custom rule
        default: .building // queued, in_progress, requested, pending
        }
    }

    var started: Date? { run_started_at.flatMap { try? Date($0, strategy: .iso8601) } }

    func workflow(_ pending: Pending? = nil, failure: String? = nil) -> DeployWorkflow {
        let detail = switch (status, conclusion) {
        case ("completed", "timed_out"): "Timed out"
        case ("completed", "startup_failure"): "Could not start"
        case ("completed", "action_required"): "Action required"
        case ("completed", "skipped"): "Skipped"
        case ("completed", "neutral"): "Neutral"
        case ("completed", "stale"): "Stale"
        case ("queued", _), ("requested", _), ("pending", _): "Queued"
        case ("waiting", _): pending?.short ?? "Waiting"
        default: state.label
        }
        return DeployWorkflow(id: id, name: name ?? "Workflow \(id)", state: state,
                              detail: state == .failed ? failure ?? detail : detail, attempt: run_attempt ?? 1,
                              url: html_url.flatMap(URL.init(string:)))
    }

    /// A re-run keeps its original created_at; count it from when the new attempt started.
    var created: Date {
        let original = created_at.flatMap { try? Date($0, strategy: .iso8601) } ?? .distantPast
        return (run_attempt ?? 1) > 1 ? (started ?? original) : original
    }

    /// All runs for one commit become one deploy: building if any run is, else failed if any failed, else waiting
    /// if any waits for approval. An active build beats a pause, and a real failure is news even while another waits.
    static func deploy(sha: String, runs: [Run], pending: [Int: Pending] = [:], failures: [Int: String] = [:],
                       projectID: String, repo: Repo, account: Account) -> Deploy {
        let states = runs.map(\.state)
        let state: DeployState = states.contains(.building) ? .building
            : states.contains(.failed) ? .failed
            : states.contains(.waiting) ? .waiting
            : states.contains(.ready) ? .ready : .canceled
        let waitingOn = state == .waiting ? runs.filter { $0.state == .waiting }.compactMap { pending[$0.id] }.first : nil
        let first = runs.min { $0.created < $1.created }!
        let createdAt = state == .failed ? (runs.filter { $0.state == .failed }.map(\.created).max() ?? first.created) : first.created
        let firstStart = runs.compactMap(\.started).min()
        let startedAt = firstStart ?? createdAt
        let ended = state == .ready ? runs.compactMap { $0.updated_at.flatMap { try? Date($0, strategy: .iso8601) } }.max() : nil
        let defaultBranch = repo.default_branch ?? "main"
        // PR runs build the PR's code even when its branch is called main (forks), so they're previews.
        let production = runs.contains { $0.head_branch == defaultBranch && !["pull_request", "pull_request_target"].contains($0.event ?? "") }
        let commit = first.head_commit?.message?.components(separatedBy: .newlines).first
        let label = runs.count == 1 ? first.workflow().name : "\(runs.count) workflows"
        // Why it failed: the newest failed run that says, named when the commit ran more than one workflow.
        let explained = runs.filter { $0.state == .failed && failures[$0.id] != nil }.sorted { $0.created > $1.created }
        let failureDetail = explained.first.map { run in
            let more = explained.count - 1
            return (runs.count > 1 ? "\(run.workflow().name): " : "") + failures[run.id]!
                + (more > 0 ? " (+\(more) more workflow\(more == 1 ? "" : "s"))" : "")
        }
        return Deploy(
            id: "gh:\(repo.full_name):\(sha)",
            provider: .github,
            projectID: projectID,
            projectName: repo.name,
            accountLabel: account.label,
            team: repo.owner,
            state: state,
            isProduction: production,
            branch: first.head_branch,
            message: [label, commit].compactMap { $0 }.joined(separator: ": "),
            createdAt: createdAt,
            startedAt: firstStart,
            duration: ended.map { $0.timeIntervalSince(startedAt) }.flatMap { $0 > 0 ? $0 : nil },
            url: runs.count == 1 ? first.html_url.flatMap(URL.init(string:))
                : URL(string: "https://github.com/\(repo.full_name)/commit/\(sha)/checks"),
            siteURL: nil,
            projectURL: URL(string: "https://github.com/\(repo.full_name)/actions"),
            commit: first.head_sha,
            failureDetail: state == .failed ? failureDetail : nil,
            failureSignature: runs.filter { $0.state == .failed }.map { "\($0.id):\($0.run_attempt ?? 1)" }.sorted().joined(separator: ","),
            workflows: runs.map { $0.workflow(pending[$0.id], failure: failures[$0.id]) }.sorted {
                let order: [DeployState] = [.building, .failed, .waiting, .ready, .canceled]
                let left = order.firstIndex(of: $0.state)!
                let right = order.firstIndex(of: $1.state)!
                if left != right { return left < right }
                if $0.name != $1.name { return $0.name < $1.name }
                return $0.id < $1.id
            },
            waitingDetail: waitingOn?.detail,
            canApprove: waitingOn?.canApprove
        )
    }
}

/// GET /repos/{owner}/{repo}/actions/runs/{id}/attempts/{attempt}/jobs: one attempt's jobs and their steps.
private struct JobsResponse: Decodable {
    let jobs: [Job]
    struct Job: Decodable {
        let name: String?
        let conclusion: String?
        let steps: [Step]?
    }
    struct Step: Decodable {
        let name: String?
        let conclusion: String?
    }

    /// "build › Run npm test": the first failed job in API order and its first failed step, "(+2 more)" for the
    /// other failed jobs. Cancelled and skipped jobs (fail-fast, `needs`) aren't failures. nil when none failed.
    var summary: String? {
        let failed = jobs.filter { ["failure", "timed_out"].contains($0.conclusion ?? "") }
        guard let job = failed.first else { return nil }
        let name = job.name?.nilIfEmpty ?? "Job"
        let text = if let step = job.steps?.first(where: { $0.conclusion == "failure" })?.name?.nilIfEmpty {
            "\(name) › \(step)"
        } else {
            job.conclusion == "timed_out" ? "\(name) timed out" : "\(name) failed"
        }
        return failed.count > 1 ? "\(text) (+\(failed.count - 1) more)" : text
    }
}

/// GET /repos/{owner}/{repo}/actions/runs/{id}/pending_deployments: one per environment the run waits on.
private struct PendingDeployment: Decodable {
    let environment: Environment?
    /// Minutes.
    let wait_timer: Int?
    let current_user_can_approve: Bool?
    /// Users or teams; only whether there are any matters here.
    let reviewers: [Reviewer]?
    struct Environment: Decodable { let name: String? }
    struct Reviewer: Decodable {}
}

/// What a waiting run waits on, in words: `short` for its workflow line, `detail` for the deploy row.
struct Pending: Equatable {
    let short: String
    let detail: String
    let canApprove: Bool

    /// nil for an empty list: nothing to say beyond "Waiting".
    fileprivate init?(_ list: [PendingDeployment]) {
        guard !list.isEmpty else { return nil }
        var names: [String] = []
        for name in list.compactMap({ $0.environment?.name?.nilIfEmpty }) where !names.contains(name) { names.append(name) }
        let place = names.joined(separator: ", ")
        let text: String
        if list.contains(where: { !($0.reviewers ?? []).isEmpty }) {
            (short, text) = ("Waiting for approval", place.isEmpty ? "Needs approval to deploy" : "Needs approval to deploy to \(place)")
        } else if list.contains(where: { ($0.wait_timer ?? 0) > 0 }) {
            (short, text) = ("Wait timer", place.isEmpty ? "Wait timer" : "Wait timer for \(place)")
        } else {
            (short, text) = ("Waiting on rules", place.isEmpty ? "Waiting on protection rules" : "Waiting on protection rules for \(place)")
        }
        canApprove = list.contains { $0.current_user_can_approve == true }
        detail = canApprove ? text + " · you can approve" : text
    }
}
