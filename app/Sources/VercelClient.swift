import Foundation
import os

/// One `/v10/projects` call per team returns every project with its latest deploys,
/// so a refresh costs 1 + teams requests no matter how many projects are picked.
/// A recent failed deploy costs one or two more (`failureDetails`), once per session.
struct VercelClient: ProviderClient {
    let token: String

    /// Why each failed deploy failed, by deployment id. A finished deploy never changes, so a good read is kept for
    /// the session; a failed one (403, 404, network, rate limit) is retried no sooner than 10 minutes later.
    // ponytail: never pruned; one entry per failed deploy, gone on relaunch.
    fileprivate static let failureReads = OSAllocatedUnfairLock<[String: FailureRead]>(initialState: [:])
    fileprivate enum FailureRead { case read(String?), failed(Date) }

    /// Projects from every team the token can see. A team that refuses (SSO-enforced, removed)
    /// is reported in `unreachable` instead of failing the whole account.
    func projects(account: Account, teams: Set<String>, discover: Bool) async throws -> (projects: [Project], unreachable: [TeamRef], rateLimited: Bool) {
        let response: TeamsResponse = try await get("/v2/teams", ["limit": "100"])
        let teams = response.teams.filter { discover || teams.contains($0.id) }
        let results = await withTaskGroup(of: (team: TeamRef, projects: [Project], error: Error?).self) { group in
            for team in teams { group.addTask { await fetch(team, account: account) } }
            return await group.reduce(into: []) { $0.append($1) }
        }
        let failed = results.filter { $0.error != nil }
        let rateLimit = failed.first { ($0.error as? AppError)?.isRateLimit == true }?.error
        if failed.count == teams.count, let error = rateLimit ?? failed.first?.error { throw error }
        return (results.flatMap(\.projects), failed.map(\.team), rateLimit != nil)
    }

    private func fetch(_ team: Team, account: Account) async -> (team: TeamRef, projects: [Project], error: Error?) {
        let ref = TeamRef(id: team.id, name: team.name ?? team.slug)
        var out: [VProject] = []
        do {
            var until: Int?
            repeat {
                var query = ["teamId": team.id, "limit": "100"]
                if let until { query["until"] = String(until) }
                let page: ProjectsResponse = try await get("/v10/projects", query)
                out += page.projects
                let next = page.pagination?.next
                until = next == until ? nil : next // a repeating cursor would loop forever
            } while until != nil
            // The build log first: its error line says what broke, where `errorMessage` mostly says only
            // `Command "npm run build" exited with 1`. So one call for most failures, and the deployment itself only
            // when the log has no error line (install or setup failures, plan limits).
            let failures = await Self.failureDetails(out.flatMap(\.deployments)) { id in
                let events: [Lossy<VEvent>] = try await get("/v3/deployments/\(id)/events",
                                                            ["teamId": team.id, "builds": "1", "direction": "backward", "limit": "200"])
                return Self.chronological(events)
            } error: { id in
                let d: VDeploymentError = try await get("/v13/deployments/\(id)", ["teamId": team.id])
                return d.errorMessage?.trimmingCharacters(in: .whitespacesAndNewlines).nilIfEmpty ?? d.errorCode?.nilIfEmpty
            }
            return (ref, out.map { $0.project(team: team, account: account, failures: failures) }, nil)
        } catch {
            return (ref, [], error)
        }
    }

    /// Team name for a single-team token, else the Vercel username.
    func suggestedLabel() async throws -> String {
        let teams: TeamsResponse = try await get("/v2/teams", ["limit": "2"])
        if teams.teams.count == 1, let team = teams.teams.first { return team.name ?? team.slug }
        let me: UserResponse = try await get("/v2/user", [:])
        return me.user.name ?? me.user.username
    }

    func tokenExpiry(teams: [String]) async -> Date?? {
        guard let current: TokenExpiry.VercelToken = try? await get("/v5/user/tokens/current", [:]) else { return nil }
        return .some(current.expiry)
    }

    /// Why each recent failed deploy failed, by deployment id: the build log's first error line, else the
    /// deployment's error message. Newest 3 failed deploys per team from the last 7 days; one with an alias error
    /// (the build worked, the domain didn't) keeps that text and isn't read. A failed read only costs the detail:
    /// the deploy still shows as failed, and the team isn't marked unreachable or rate limited for it.
    fileprivate static func failureDetails(_ deploys: [VDeployment], now: Date = .now,
                                           log: (String) async throws -> [String],
                                           error: (String) async throws -> String?) async -> [String: String] {
        var details: [String: String] = [:]
        let candidates = deploys.filter {
            $0.readyState == "ERROR" && $0.aliasDetail == nil
                && now.timeIntervalSince1970 - $0.createdAt / 1000 < 7 * 86_400
        }
        for deploy in candidates.sorted(by: { $0.createdAt > $1.createdAt }).prefix(3) {
            switch failureReads.withLock({ $0[deploy.id] }) {
            case .read(let detail):
                details[deploy.id] = detail
                continue
            case .failed(let at) where now.timeIntervalSince(at) < 600:
                continue
            default: break
            }
            do {
                var found = firstErrorLine(try await log(deploy.id))
                if found == nil { found = try await error(deploy.id).map { tidy($0) } }
                let detail = found
                details[deploy.id] = detail
                failureReads.withLock { $0[deploy.id] = .read(detail) }
            } catch {
                // Another account may have read it already; don't trade a good read for a failure.
                failureReads.withLock { if case .read = $0[deploy.id] {} else { $0[deploy.id] = .failed(now) } }
            }
        }
        return details
    }

    /// Log lines oldest first. `direction=backward` sends the newest first (checked on a real failed deploy: the
    /// closing `Error: Command "npm run build" exited with 1` comes first, serials descending). An odd event is skipped.
    fileprivate static func chronological(_ events: [Lossy<VEvent>]) -> [String] {
        events.reversed().compactMap { $0.value?.text }
    }

    /// The first line in a build log (oldest first) that names an error, tidied, or nil. Skips the lines that only
    /// say a build failed (`- 25 errors`, `Error: Command "npm run build" exited with 1`, `Failed to compile.`) and
    /// npm's lifecycle noise. `error during build:` (Vite) puts the error on the next line, so that line counts.
    // ponytail: a keyword heuristic, not a parser per framework. Add a pattern when a common tool's line is missed.
    static func firstErrorLine(_ lines: [String]) -> String? {
        let clean = lines.map { tidy($0, limit: .max) } // match on the whole line, cap what is shown
        // Code frames (`>  8 |     <Alert ...`) quote source, not the error. Turborepo's `web:build: ` prefix too, but not `: 1 |` inside a type.
        let noise = #/(?i)^npm (err!|error)|^([\w@\/.-]+:[\w-]+: )?>?\s*\d+ \||elifecycle|exited with \d+|exited \(\d+\)|exit code \d+|^-?\s*\d+ errors?$|^found \d+ errors?|build failed with \d+ errors?|build error occurred|failed to compile|^error:?$|\binfo:/#
        // A warning that mentions an error isn't one, but a compiler error about a "warning" type still is.
        let warning = #/(?i)(^|[^\/@.\w-])warn(ing)?s?(?![\w\/.-])/#
        let compilerError = #/(?i)(^|: )type error:|\berror ts\(?\d+|\berror\[e\d+\]/#
        for (i, line) in clean.enumerated() {
            if line.contains(#/(?i)^error during build:?$/#) {
                if let next = clean[(i + 1)...].first(where: { !$0.isEmpty }), !next.contains(noise) { return tidy(next) }
                continue
            }
            // "error" as a word of its own: not /error (a route), error.astro, @acme/error-tracking or "errors".
            if line.contains(#/(?i)(^|[^\/@.\w-])error(?![\w\/.-])|module not found/#) && !line.contains(noise)
                && (line.contains(compilerError) || !line.contains(warning)) { return tidy(line) }
        }
        return nil
    }

    /// ANSI colors out, whitespace collapsed, Vercel's checkout path dropped, at most `limit` characters.
    static func tidy(_ line: String, limit: Int = 160) -> String {
        let plain = line.replacing(#/\u{1B}\[[0-9;?]*[ -\/]*[@-~]/#, with: "").replacing("/vercel/path0/", with: "")
        let text = plain.split(whereSeparator: \.isWhitespace).joined(separator: " ")
        return text.count > limit ? String(text.prefix(limit - 1)) + "…" : text
    }

    private func get<T: Decodable>(_ path: String, _ query: [String: String]) async throws -> T {
        try await getJSON("https://api.vercel.com", path, query, token: token, provider: .vercel)
    }
}

// MARK: - Wire format (only the fields we use, everything else ignored)

private struct TeamsResponse: Decodable {
    let teams: [Team]
}

private struct Team: Decodable {
    let id: String
    let slug: String
    let name: String?
}

private struct UserResponse: Decodable {
    let user: User
    struct User: Decodable { let username: String; let name: String? }
}

private struct ProjectsResponse: Decodable {
    let projects: [VProject]
    let pagination: Pagination?
    struct Pagination: Decodable { let next: Int? }
}

private struct VProject: Decodable {
    let id: String
    let name: String
    let latestDeployments: [VDeployment]
    let production: VDeployment?

    enum CodingKeys: String, CodingKey { case id, name, latestDeployments, targets }
    struct Targets: Decodable { let production: VDeployment? }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        name = try c.decode(String.self, forKey: .name)
        // Lenient: a weird deploy payload shouldn't drop the whole project list.
        latestDeployments = ((try? c.decode([Lossy<VDeployment>].self, forKey: .latestDeployments)) ?? []).compactMap(\.value)
        production = (try? c.decode(Targets.self, forKey: .targets))?.production
    }

    /// Latest deploys plus the production one, each once.
    var deployments: [VDeployment] {
        var seen = Set<String>()
        return (latestDeployments + [production].compactMap { $0 }).filter { seen.insert($0.id).inserted }
    }

    func project(team: Team, account: Account, failures: [String: String] = [:]) -> Project {
        let deploys = deployments
            .map { $0.deploy(project: self, team: team, account: account, failure: failures[$0.id]) }
            .sorted { $0.createdAt > $1.createdAt }
        return Project(id: id, name: name, accountID: account.id, teamID: team.id, team: team.name ?? team.slug, latest: deploys)
    }
}

/// Decodes to nil instead of failing the surrounding array.
private struct Lossy<T: Decodable>: Decodable {
    let value: T?
    init(from decoder: Decoder) throws { value = try? T(from: decoder) }
}

private struct VDeployment: Decodable {
    let id: String
    let readyState: String?
    let aliasError: AliasError?
    struct AliasError: Decodable { let message: String?; let code: String? }
    let target: String?
    let url: String?
    let createdAt: Double
    let buildingAt: Double?
    let readyAt: Double?
    let meta: Meta?

    struct Meta: Decodable {
        let githubCommitMessage, githubCommitRef, githubCommitSha: String?
        let gitlabCommitMessage, gitlabCommitRef, gitlabCommitSha: String?
        let bitbucketCommitMessage, bitbucketCommitRef, bitbucketCommitSha: String?
    }

    var aliasDetail: String? {
        let message = aliasError?.message?.trimmingCharacters(in: .whitespacesAndNewlines).nilIfEmpty
        let code = aliasError?.code?.trimmingCharacters(in: .whitespacesAndNewlines).nilIfEmpty
        if let message, let code { return "\(message) (\(code))" }
        return message ?? code
    }

    func deploy(project: VProject, team: Team, account: Account, failure: String? = nil) -> Deploy {
        let state: DeployState = switch readyState {
        case "READY": .ready
        case "ERROR": .failed
        case "CANCELED": .canceled
        default: .building // QUEUED, INITIALIZING, BUILDING
        }
        let slug = id.hasPrefix("dpl_") ? String(id.dropFirst(4)) : id
        return Deploy(
            id: id,
            provider: .vercel,
            projectID: project.id,
            projectName: project.name,
            accountLabel: account.label,
            team: team.name ?? team.slug,
            state: state,
            isProduction: target == "production",
            branch: meta?.githubCommitRef ?? meta?.gitlabCommitRef ?? meta?.bitbucketCommitRef,
            message: meta?.githubCommitMessage ?? meta?.gitlabCommitMessage ?? meta?.bitbucketCommitMessage,
            createdAt: Date(timeIntervalSince1970: createdAt / 1000),
            startedAt: buildingAt.map { Date(timeIntervalSince1970: $0 / 1000) }, // nil while QUEUED
            duration: state != .ready ? nil : readyAt.map { ($0 - (buildingAt ?? createdAt)) / 1000 }.flatMap { $0 > 0 ? $0 : nil },
            url: URL(string: "https://vercel.com/\(team.slug)/\(project.name)/\(slug)"),
            siteURL: url.flatMap { URL(string: "https://\($0)") },
            projectURL: URL(string: "https://vercel.com/\(team.slug)/\(project.name)"),
            commit: meta?.githubCommitSha ?? meta?.gitlabCommitSha ?? meta?.bitbucketCommitSha,
            failureDetail: state == .failed ? failure ?? aliasDetail : nil
        )
    }
}

/// GET /v3/deployments/{id}/events?builds=1: build log lines, newest first with direction=backward.
private struct VEvent: Decodable {
    let text: String?
}

/// GET /v13/deployments/{id}: only why it failed (`errorCode` BUILD_UTILS_SPAWN_1, `errorMessage` Command "…" exited with 1).
private struct VDeploymentError: Decodable {
    let errorCode: String?
    let errorMessage: String?
}
