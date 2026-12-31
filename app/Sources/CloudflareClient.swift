import Foundation

/// Workers + Pages across every Cloudflare account the token can see.
/// Per account: one `/workers/scripts` call (all Workers, last deploy time), each Worker's latest
/// Workers Build (git CI, 20 Workers per call), plus paged `/pages/projects` (each project's latest and
/// production deploy with build stage).
/// A recent failed build costs its log once per session (`explained`): one call for Pages, one per ~500 lines for Workers.
struct CloudflareClient: ProviderClient {
    let token: String

    func projects(account: Account, teams: Set<String>, discover: Bool) async throws -> (projects: [Project], unreachable: [TeamRef], rateLimited: Bool) {
        let accounts = try await allAccounts().filter { discover || teams.contains($0.id) }
        // All accounts at once: 18 accounts one by one took ~15s.
        let results = await withTaskGroup(of: (team: TeamRef, projects: [Project], error: Error?).self) { group in
            for cf in accounts { group.addTask { await fetch(cf, account: account) } }
            return await group.reduce(into: []) { $0.append($1) }
        }
        let failed = results.filter { $0.error != nil }
        let rateLimit = failed.first { ($0.error as? AppError)?.isRateLimit == true }?.error
        if failed.count == accounts.count, failed.allSatisfy({ $0.projects.isEmpty }), let error = rateLimit ?? failed.first?.error { throw error }
        return (results.flatMap(\.projects), failed.map(\.team), rateLimit != nil)
    }

    /// Workers and Pages for one Cloudflare account. An account can allow Workers but refuse Pages (403),
    /// and that's fine. A blip (429, 5xx, offline) on either one marks the account unreachable so the
    /// Store keeps its last-known projects instead of dropping half of them.
    private func fetch(_ cf: CFAccount, account: Account) async -> (team: TeamRef, projects: [Project], error: Error?) {
        var out: [Project] = []
        var errors: [Error] = []
        do {
            let scripts: Envelope<[Script]> = try await get("/accounts/\(cf.id)/workers/scripts", [:])
            var builds: [String: Build] = [:]
            do {
                // ponytail: chunks run one after another; a task group if an account has hundreds of Workers.
                let tags = scripts.result.compactMap(\.tag)
                for start in stride(from: 0, to: tags.count, by: 20) {
                    let ids = tags[start..<min(start + 20, tags.count)].joined(separator: ",")
                    let latest: Envelope<LatestBuilds> = try await get("/accounts/\(cf.id)/builds/builds/latest", ["external_script_ids": ids])
                    builds.merge(latest.result.builds ?? [:]) { a, _ in a }
                }
            } catch AppError.http(let code, _) where code < 500 && code != 429 {
                // Token without Workers Builds Configuration: Read (the API docs call it Workers CI Read). Workers still show, just without git builds.
            } catch { errors.append(error) } // a blip: keep last-known rather than flash the wrangler row
            out += scripts.result.map { $0.project(cf: cf, account: account, build: $0.tag.flatMap { builds[$0] }) }
        } catch { errors.append(error) }
        do {
            var page = 1
            while true {
                // per_page caps at 10 for this endpoint (25 and 50 return error 8000024).
                let pages: Envelope<[PagesProject]> = try await get("/accounts/\(cf.id)/pages/projects", ["per_page": "10", "page": String(page)])
                out += pages.result.map { $0.project(cf: cf, account: account) }
                guard let info = pages.result_info, let total = info.total_pages, page < total else { break }
                page += 1
            }
        } catch { errors.append(error) }
        let transient = errors.first { ($0 as? AppError)?.isRateLimit == true }
            ?? errors.first { !(($0 as? AppError)?.isAuth ?? false) }
        let error = transient ?? (errors.count == 2 ? errors[0] : nil)
        // Not during a blip: the Store keeps its last-known rows then, and a rate limit needs fewer calls.
        if error == nil { out = await Self.explained(out) { try await log($0, cf: cf) } }
        return (TeamRef(id: cf.id, name: cf.name), out, error)
    }

    /// The account name for a single-account token, else the user's email.
    func suggestedLabel() async throws -> String {
        let accounts = try await allAccounts()
        if accounts.count == 1, let only = accounts.first { return only.name }
        let me: Envelope<User> = try await get("/user", [:])
        return me.result.email ?? "Cloudflare"
    }

    /// User tokens verify at /user; account-owned ones (cfat_) only under one of their accounts.
    func tokenExpiry(teams: [String]) async -> Date?? {
        if let verify: TokenExpiry.CloudflareVerify = try? await get("/user/tokens/verify", [:]) { return verify.expiry }
        guard let account = teams.first,
              let verify: TokenExpiry.CloudflareVerify = try? await get("/accounts/\(account)/tokens/verify", [:]) else { return nil }
        return verify.expiry
    }

    /// The projects with each recent failed deploy saying what broke, when its build log does. Otherwise it keeps the
    /// text it had ("Build terminated", the failed Pages stage).
    static func explained(_ projects: [Project], now: Date = .now, log: (Deploy) async throws -> [String]?) async -> [Project] {
        let failed = projects.flatMap(\.latest).filter { $0.state == .failed }
        let details = await FailureReads.details(failed.map { ($0.id, $0.createdAt) }, now: now) { id in
            guard let deploy = failed.first(where: { $0.id == id }) else { return nil }
            guard let lines = try await log(deploy) else { return nil }
            // Read before Cloudflare stored it: a failed read, so it's read again later.
            guard !lines.isEmpty else { throw URLError(.zeroByteResource) }
            return failureLine(lines)
        }
        var out = projects
        for p in out.indices {
            for d in out[p].latest.indices {
                if let detail = details[out[p].latest[d].id] { out[p].latest[d].failureDetail = detail }
            }
        }
        return out
    }

    /// A failed deploy's build log, oldest line first. Empty when there's none yet, nil when its end is out of reach.
    private func log(_ deploy: Deploy, cf: CFAccount) async throws -> [String]? {
        if deploy.projectID.hasPrefix("cf-pages:") {
            let log: Envelope<PagesLog> = try await get("/accounts/\(cf.id)/pages/projects/\(deploy.projectName)/deployments/\(deploy.id)/history/logs", [:])
            return log.result.includes_container_logs == false ? [] : log.result.data.compactMap { $0.value?.line }
        }
        // Pages only go forward and the error is at the end. ponytail: 10 pages is ~5,000 lines; a longer log
        // explains nothing, since its start would name the wrong error.
        var lines: [String] = []
        var cursor: String?
        for _ in 0..<10 {
            let page: Envelope<BuildLog> = try await get("/accounts/\(cf.id)/builds/builds/\(deploy.id)/logs", cursor.map { ["cursor": $0] } ?? [:])
            lines += page.result.lines.compactMap { $0.value?.text }
            guard page.result.truncated == true else { return lines }
            guard let next = page.result.cursor, next != cursor else { break }
            cursor = next
        }
        return nil
    }

    /// The most useful line in a failed build's log (oldest first), tidied, or nil. Only the step that failed is
    /// searched: what the install or build printed before a failed deploy isn't why it failed. In order: an error
    /// line, a command the shell couldn't find, pnpm's own error or a build Cloudflare refused, npm's own error, Cloudflare's summary.
    // ponytail: a keyword heuristic like Vercel's. Add a pattern when a common tool's line is missed.
    static func failureLine(_ log: [String]) -> String? {
        let raw = log.flatMap { $0.split(whereSeparator: \.isNewline) }
        let lines = raw.map { String(VercelClient.tidy(String($0), limit: .max).trimmingPrefix(#/▲ /#)) } // Pages runs `vercel build`
        let stepStart = #/^(Executing user .*command: |Installing project dependencies: |Success: (Build|Deploy) command completed)/#
        // Passing tests named after errors, wrangler's empty `✘ [ERROR]` and closing notes, Cloudflare's summaries, and
        // lines that print a variable's value (`env.NAME ("value")`, `- NAME: "value"`, the `-`/`+` lines of wrangler's
        // config diff, a shell's `set -x` echo, `NAME=value`): never show those.
        let noise = #/^([✔✓√] |env\.|[+-] |[A-Z_][A-Z0-9_]*=|✘ \[ERROR\]$|Failed: |Wrangler \w+ failed with|If you think this is a bug|🪵|$)/#
        // Wrangler lists the bindings with their values before it deploys (and before that, a diff against the
        // dashboard's config when they differ), and a value can wrap or span lines of any shape. From there on only wrangler's own errors count, and the indented reason under a failed API request.
        let bindings = #/(?i)has access to the following bindings:$|differs from the remote configuration of your Worker/#
        let apiFailed = "✘ [ERROR] A request to the Cloudflare API"
        var step: [String] = []
        var listed = false, reasonNext = false
        for i in (lines.lastIndex { $0.contains(stepStart) }.map { $0 + 1 } ?? 0)..<lines.count where !lines[i].isEmpty {
            let line = lines[i]
            if line.contains(bindings) { listed = true }
            let allowed = !listed || line.hasPrefix("✘ [ERROR] ") || (reasonNext && raw[i].first?.isWhitespace == true)
            if allowed, !line.contains(noise) { step.append(line) }
            reasonNext = line.hasPrefix(apiFailed)
        }

        if let line = VercelClient.firstErrorLine(step) {
            // Wrangler names the endpoint first and says why on the next line.
            if line.hasPrefix(apiFailed), let i = step.firstIndex(where: { $0.hasPrefix(apiFailed) }), i + 1 < step.count {
                return VercelClient.tidy(step[i + 1])
            }
            return String(line.trimmingPrefix(#/(✘ \[ERROR\]|ERROR) /#))
        }
        if let line = step.first(where: { $0.contains(#/^Build failed: |^ERR_PNPM_\w+|^(/bin/)?(ba)?sh: .*not found$/#) }) { return VercelClient.tidy(line) }
        // npm says why in its first line of prose, among error codes, paths and usage.
        let npmNoise = #/^npm (error|ERR!)( (code|errno|syscall|path|workspace|location|command|signal|Lifecycle script|A complete log)\b.*)?$/#
        if let line = step.first(where: { $0.contains(#/^npm (error|ERR!)/#) && !$0.contains(npmNoise) }) { return VercelClient.tidy(line) }
        // "Failed: error occurred while running deploy command" reads "Deploy command failed".
        guard let summary = lines.last(where: { $0.hasPrefix("Failed: ") }) else { return nil }
        let what = summary.trimmingPrefix(#/Failed: (error occurred while (running )?)?/#)
        let text = what.prefix(1).uppercased() + what.dropFirst()
        return VercelClient.tidy(summary.contains("error occurred while") ? "\(text) failed" : text)
    }

    private func allAccounts() async throws -> [CFAccount] {
        var out: [CFAccount] = []
        var page = 1
        while true {
            let response: Envelope<[CFAccount]> = try await get("/accounts", ["per_page": "50", "page": String(page)])
            out += response.result
            guard let info = response.result_info, let total = info.total_pages, page < total else { return out }
            page += 1
        }
    }

    private func get<T: Decodable>(_ path: String, _ query: [String: String]) async throws -> T {
        try await getJSON("https://api.cloudflare.com/client/v4", path, query, token: token, provider: .cloudflare)
    }
}

// MARK: - Wire format

private struct Envelope<T: Decodable>: Decodable {
    let result: T
    let result_info: Info?
    struct Info: Decodable { let total_pages: Int? }
}

private struct User: Decodable {
    let email: String?
}

private struct CFAccount: Decodable {
    let id: String
    let name: String
}

private func date(_ string: String?) -> Date? {
    string.flatMap { try? Date($0, strategy: .iso8601) }
}

private struct Script: Decodable {
    let id: String // the Worker name
    let tag: String? // what Workers Builds calls external_script_id
    let modified_on: String?
    let etag: String?
    let last_deployed_from: String?
    let routes: [Route]?
    struct Route: Decodable { let pattern: String }

    func project(cf: CFAccount, account: Account, build: Build?) -> Project {
        let projectID = "cf-worker:\(cf.id):\(id)"
        let deployed = date(modified_on) ?? .distantPast
        // Route patterns look like "example.com/path*"; good enough for an "Open site" link.
        let site = routes?.first.map {
            $0.pattern.replacingOccurrences(of: "*", with: "")
                .replacingOccurrences(of: "https://", with: "").replacingOccurrences(of: "http://", with: "")
        }
            .flatMap { $0.hasPrefix(".") ? nil : URL(string: "https://\($0)") }
        let dashboard = URL(string: "https://dash.cloudflare.com/\(cf.id)/workers/services/view/\(id)/production")
        let source = last_deployed_from.flatMap { $0.isEmpty ? nil : $0 }
        let deploy = Deploy(
            // etag is the script content hash: it moves on a code deploy but not on a secret or setting edit,
            // which would otherwise post a false "Deployed". (deployment_id comes back empty in the list.)
            // ponytail: a config-only redeploy with identical code won't notify; fetch /deployments if that matters.
            id: "\(projectID):\(etag.flatMap { $0.isEmpty ? nil : $0 } ?? modified_on ?? "")",
            provider: .cloudflare,
            projectID: projectID,
            projectName: id,
            accountLabel: account.label,
            team: cf.name,
            state: .ready, // a Worker version is live the moment it exists
            isProduction: true,
            branch: nil,
            message: source.map { "Deployed with \($0 == "cf_cli" ? "cf" : $0)" },
            createdAt: deployed,
            startedAt: deployed,
            duration: nil,
            url: dashboard,
            siteURL: site,
            projectURL: dashboard,
            isManual: true
        )
        guard let build, let uuid = build.build_uuid, let created = date(build.created_on) else {
            return Project(id: projectID, name: id, accountID: account.id, teamID: cf.id, team: cf.name, latest: [deploy])
        }
        let meta = build.build_trigger_metadata
        // Non-production branches run `wrangler versions upload`: a preview, the live script doesn't move.
        let isProduction = !(meta?.deploy_command ?? "").contains("versions upload")
        let state: DeployState = switch (build.status, build.build_outcome) {
        case ("stopped", "success"): .ready
        case ("stopped", "fail"), ("stopped", "terminated"): .failed
        case ("stopped", _): .canceled // cancelled, skipped
        default: .building // queued, initializing, running
        }
        let started = date(build.running_on) ?? date(build.initializing_on) ?? created
        let stopped = date(build.stopped_on)
        let built = Deploy(
            id: uuid,
            provider: .cloudflare,
            projectID: projectID,
            projectName: id,
            accountLabel: account.label,
            team: cf.name,
            state: state,
            isProduction: isProduction,
            branch: meta?.branch,
            message: meta?.commit_message,
            createdAt: created,
            startedAt: date(build.running_on), // nil while queued or initializing
            duration: state == .ready ? stopped.map { $0.timeIntervalSince(started) }.flatMap { $0 > 0 ? $0 : nil } : nil,
            url: URL(string: "https://dash.cloudflare.com/\(cf.id)/workers/services/view/\(id)/production/builds/\(uuid)"),
            siteURL: site,
            projectURL: dashboard,
            commit: meta?.commit_hash,
            failureDetail: state == .failed && build.build_outcome == "terminated" ? "Build terminated" : nil
        )
        // The build's own `wrangler deploy` moves the script mid-build. That script change is this build, not
        // a separate "Deployed with wrangler", so hide it; a wrangler deploy after the build ends still shows.
        // A script change from before this build (the previous build's deploy) stays hidden too: un-hiding it when
        // a new build starts made it look brand new and posted a false "Yep, it's live." at the start of every build.
        // ponytail: 60s slack between the build's deploy step and stopped_on; widen if Cloudflare lags more.
        let fromBuild = isProduction && (stopped.map { deployed <= $0.addingTimeInterval(60) } ?? true)
        let latest = (fromBuild ? [built] : [built, deploy]).sorted { $0.createdAt > $1.createdAt }
        return Project(id: projectID, name: id, accountID: account.id, teamID: cf.id, team: cf.name, latest: latest)
    }
}

private struct LatestBuilds: Decodable {
    let builds: [String: Build]? // keyed by script tag
}

private struct Build: Decodable {
    let build_uuid: String?
    let status: String? // queued, initializing, running, stopped
    let build_outcome: String? // success, fail, skipped, cancelled, terminated (once stopped)
    let created_on: String?
    let initializing_on: String?
    let running_on: String?
    let stopped_on: String?
    let build_trigger_metadata: Metadata?
    struct Metadata: Decodable {
        let branch: String?
        let commit_hash: String?
        let commit_message: String?
        let deploy_command: String?
    }
}

/// GET /builds/builds/{uuid}/logs: one page, oldest line first. `cursor` reads on while `truncated`.
private struct BuildLog: Decodable {
    let cursor: String?
    let truncated: Bool?
    let lines: [Lossy<Line>]
    /// `[1797359195690, "Initializing build environment..."]`
    struct Line: Decodable {
        let text: String
        init(from decoder: Decoder) throws {
            var row = try decoder.unkeyedContainer()
            _ = try row.decode(Double.self)
            text = try row.decode(String.self)
        }
    }
}

/// GET /pages/projects/{name}/deployments/{id}/history/logs: the whole log.
private struct PagesLog: Decodable {
    let includes_container_logs: Bool? // false: the build's own output isn't in it
    let data: [Lossy<Line>]
    struct Line: Decodable { let line: String }
}

private struct PagesProject: Decodable {
    let id: String
    let name: String
    let latest_deployment: PagesDeploy?
    let canonical_deployment: PagesDeploy?

    func project(cf: CFAccount, account: Account) -> Project {
        let projectID = "cf-pages:\(id)"
        var seen = Set<String>()
        let deploys = [latest_deployment, canonical_deployment].compactMap { $0 }
            .filter { seen.insert($0.id).inserted }
            .map { $0.deploy(projectID: projectID, project: self, cf: cf, account: account) }
            .sorted { $0.createdAt > $1.createdAt }
        return Project(id: projectID, name: name, accountID: account.id, teamID: cf.id, team: cf.name, latest: deploys)
    }
}

private struct PagesDeploy: Decodable {
    let id: String
    let environment: String?
    let url: String?
    let created_on: String?
    let latest_stage: Stage?
    let stages: [Stage]?
    let is_skipped: Bool?
    let deployment_trigger: Trigger?

    struct Stage: Decodable {
        let name: String?
        let status: String?
        let started_on: String?
        let ended_on: String?

        var failureDetail: String? {
            guard status == "failure", let name = name?.trimmingCharacters(in: .whitespacesAndNewlines).nilIfEmpty else { return nil }
            let stage = name.replacingOccurrences(of: "_", with: " ")
            return "\(stage.prefix(1).uppercased())\(stage.dropFirst()) failed"
        }
    }

    struct Trigger: Decodable {
        let metadata: Metadata?
        struct Metadata: Decodable { let branch: String?; let commit_message: String?; let commit_hash: String? }
    }

    func deploy(projectID: String, project: PagesProject, cf: CFAccount, account: Account) -> Deploy {
        // Stages run queued → initialize → clone_repo → build → deploy. Only a successful "deploy" stage is live.
        let state: DeployState = switch (latest_stage?.status, latest_stage?.name) {
        case _ where is_skipped == true: .canceled // branch rules or watch paths skipped it; never "building"
        case ("skipped", _): .canceled
        case ("failure", _): .failed
        case ("canceled", _): .canceled
        case ("success", "deploy"): .ready
        default: .building
        }
        let created = date(created_on) ?? .distantPast
        let buildStart = stages?.first { $0.name == "build" }.flatMap { date($0.started_on) } // nil through queued, initialize, clone_repo
        let started = buildStart ?? created
        let ended = state == .ready ? date(latest_stage?.ended_on) : nil
        return Deploy(
            id: id,
            provider: .cloudflare,
            projectID: projectID,
            projectName: project.name,
            accountLabel: account.label,
            team: cf.name,
            state: state,
            isProduction: environment == "production",
            branch: deployment_trigger?.metadata?.branch,
            message: deployment_trigger?.metadata?.commit_message,
            createdAt: created,
            startedAt: buildStart,
            duration: ended.map { $0.timeIntervalSince(started) }.flatMap { $0 > 0 ? $0 : nil },
            url: URL(string: "https://dash.cloudflare.com/\(cf.id)/pages/view/\(project.name)/\(id)"),
            siteURL: url.flatMap(URL.init(string:)),
            projectURL: URL(string: "https://dash.cloudflare.com/\(cf.id)/pages/view/\(project.name)"),
            commit: deployment_trigger?.metadata?.commit_hash,
            failureDetail: state == .failed ? latest_stage?.failureDetail : nil
        )
    }
}
