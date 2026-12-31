import os
import SwiftUI

enum Provider: String, Codable, CaseIterable {
    case vercel, cloudflare, github, fly

    var name: String {
        switch self {
        case .vercel: "Vercel"
        case .cloudflare: "Cloudflare"
        case .github: "GitHub Actions"
        case .fly: "Fly.io"
        }
    }

    /// Simple Icons (CC0) logo in the asset catalog.
    var logo: String { self == .github ? "logo-githubactions" : "logo-\(rawValue)" }

    var tint: Color {
        switch self {
        case .vercel: .primary
        case .cloudflare: Color(red: 0.953, green: 0.502, blue: 0.125) // #F38020
        case .github: Color(red: 0.165, green: 0.518, blue: 0.996) // #2088FF, Actions blue
        // Simple Icons lists #24175B, a navy that vanishes on a dark menu; violet reads on both.
        case .fly: Color(red: 0.545, green: 0.361, blue: 0.965) // #8B5CF6
        }
    }

    var pitch: String {
        switch self {
        case .vercel: "Deployments and previews for every team"
        case .cloudflare: "Workers and Pages across all accounts"
        case .github: "Workflow runs for anything that deploys from CI"
        case .fly: "Releases for every app in your organizations"
        }
    }

    var tokenURL: URL {
        switch self {
        case .vercel: URL(string: "https://vercel.com/account/tokens")!
        case .cloudflare: URL(string: "https://dash.cloudflare.com/profile/api-tokens")!
        case .github: URL(string: "https://github.com/settings/personal-access-tokens/new")!
        case .fly: URL(string: "https://fly.io/docs/flyctl/tokens-create-readonly/")!
        }
    }

    var tokenHelp: String {
        switch self {
        // Vercel tokens can't be read-only (only scoped to a team or project), so say so and recommend the safest shape.
        case .vercel: "Vercel tokens can't be read-only yet, so scope each one to a single team and give it an expiration. Add one token per team; Deployed Yet? only ever reads."
        case .cloudflare: "Create a custom token with Account Settings: Read, Workers Scripts: Read, Workers Builds Configuration: Read (for git builds) and Cloudflare Pages: Read, for all accounts you want to watch."
        case .github: "Create a fine-grained token with Actions: Read and Metadata: Read on the repos you deploy from."
        case .fly: "Run `fly tokens create readonly <org> --expiry 2160h` in Terminal and paste the whole line it prints. Add one token per organization; Deployed Yet? only ever reads."
        }
    }

    /// The company, for "GitHub token for acme": the token is GitHub's, not Actions'.
    var company: String { self == .github ? "GitHub" : name }

    /// What a "team" is called here: Settings says "3 teams", "2 owners".
    var teamNoun: String {
        switch self {
        case .vercel: "team"
        case .cloudflare: "account"
        case .github: "owner"
        case .fly: "organization"
        }
    }

    var apiHost: String {
        switch self {
        case .vercel: "api.vercel.com"
        case .cloudflare: "api.cloudflare.com"
        case .github: "api.github.com"
        case .fly: "api.fly.io"
        }
    }

    func client(token: String) -> any ProviderClient {
        switch self {
        case .vercel: VercelClient(token: token)
        case .cloudflare: CloudflareClient(token: token)
        case .github: GitHubClient(token: token)
        case .fly: FlyClient(token: token)
        }
    }
}

/// One per provider. A "team" is a Vercel team, a Cloudflare account, a GitHub owner or a Fly.io organization.
protocol ProviderClient: Sendable {
    /// `discover`: list every project the token can see (Settings, auto-pick). `teams`: the teams to read
    /// deploys for; Vercel and Cloudflare read all teams when discovering, GitHub only ever reads picked repos.
    /// Teams that refuse are listed in `unreachable`; it throws only when nothing could be read.
    func projects(account: Account, teams: Set<String>, discover: Bool) async throws -> (projects: [Project], unreachable: [TeamRef], rateLimited: Bool)
    func suggestedLabel() async throws -> String
    /// When the token expires: `.some(nil)` never, outer nil couldn't tell (a failed read, never an error).
    /// `teams`: the account's teams, for Cloudflare's account-owned tokens.
    func tokenExpiry(teams: [String]) async -> Date??
}

/// A Vercel team or Cloudflare account that couldn't be (fully) read this time.
struct TeamRef: Hashable, Sendable {
    let id: String
    let name: String
}

/// Shared GET + decode for provider APIs. With a `body`, a JSON POST (Fly.io's GraphQL endpoint, which only reads).
func getJSON<T: Decodable>(_ base: String, _ path: String, _ query: [String: String], token: String, provider: Provider, body: Data? = nil) async throws -> T {
    var url = URLComponents(string: base + path)!
    if !query.isEmpty { url.queryItems = query.map { URLQueryItem(name: $0.key, value: $0.value) } }
    var request = URLRequest(url: url.url!)
    request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
    if let body {
        request.httpMethod = "POST"
        request.httpBody = body
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
    }
    let (data, response) = try await URLSession.shared.data(for: request)
    if let http = response as? HTTPURLResponse, !(200..<300).contains(http.statusCode) {
        // GitHub answers an exhausted rate limit with 403, not 429; don't call that a bad token.
        if http.statusCode == 403, http.value(forHTTPHeaderField: "x-ratelimit-remaining") == "0" {
            throw AppError.http(429, provider)
        }
        throw AppError.http(http.statusCode, provider)
    }
    if provider == .github, let http = response as? HTTPURLResponse {
        TokenExpiry.noteGitHub(token, header: http.value(forHTTPHeaderField: "github-authentication-token-expiration"))
    }
    return try JSONDecoder().decode(T.self, from: data)
}

/// Decodes to nil instead of failing the surrounding array.
struct Lossy<T: Decodable>: Decodable {
    let value: T?
    init(from decoder: Decoder) throws { value = try? T(from: decoder) }
}

/// Why recent failed deploys failed, read from the provider's build log (Vercel and Cloudflare), by deployment id.
/// A finished deploy never changes, so a good read (an empty one too) is kept for the session; a failed one (403, 404,
/// network, rate limit) is retried no sooner than 10 minutes later.
enum FailureReads {
    private enum Read { case read(String?), failed(Date) }
    // ponytail: never pruned; one entry per failed deploy, gone on relaunch.
    private static let cache = OSAllocatedUnfairLock<[String: Read]>(initialState: [:])

    /// Reads the newest 3 of `failed` from the last 7 days. Can't throw: a failed read only costs the detail, the
    /// deploy still shows as failed and its team isn't marked unreachable or rate limited for it.
    static func details(_ failed: [(id: String, createdAt: Date)], now: Date,
                        read: (String) async throws -> String?) async -> [String: String] {
        var details: [String: String] = [:]
        let recent = failed.filter { now.timeIntervalSince($0.createdAt) < 7 * 86_400 }
        for (id, _) in recent.sorted(by: { $0.createdAt > $1.createdAt }).prefix(3) {
            switch cache.withLock({ $0[id] }) {
            case .read(let detail):
                details[id] = detail
                continue
            case .failed(let at) where now.timeIntervalSince(at) < 600:
                continue
            default: break
            }
            do {
                let detail = try await read(id)
                details[id] = detail
                cache.withLock { $0[id] = .read(detail) }
            } catch {
                // Another account may have read it already; don't trade a good read for a failure.
                cache.withLock { if case .read = $0[id] {} else { $0[id] = .failed(now) } }
            }
        }
        return details
    }
}

/// How the menu bar glyph is colored, in the menu's colors. Automatic only colors what's worth a look:
/// amber while building, green for a few minutes after a deploy lands, red while something's failed.
enum IconColor: String, CaseIterable, Identifiable {
    case never, automatic, always
    var id: Self { self }
    var label: String {
        switch self {
        case .never: "Never"
        case .automatic: "Automatic"
        case .always: "Always"
        }
    }
}

/// The menu bar glyph's look: one SF Symbol per answer (building, live, failed). Every set reads the same way,
/// an open or questioning shape while building that becomes a settled one when it ships.
enum IconStyle: String, CaseIterable, Identifiable {
    case plain, circled, filled, triangle, cloud, dot
    var id: Self { self }
    var label: String {
        switch self {
        case .plain: "Plain"
        case .circled: "Circled"
        case .filled: "Filled"
        case .triangle: "Triangle"
        case .cloud: "Cloud"
        case .dot: "Dot"
        }
    }

    /// nil (no deploys yet) draws the building symbol, dimmed.
    func symbol(_ state: DeployState?) -> String {
        let (building, ready, failed): (String, String, String) = switch self {
        case .plain: ("questionmark", "checkmark", "exclamationmark")
        case .circled: ("questionmark.circle", "checkmark.circle", "exclamationmark.circle")
        case .filled: ("questionmark.circle.fill", "checkmark.circle.fill", "exclamationmark.circle.fill")
        case .triangle: ("triangle", "triangle.fill", "exclamationmark.triangle.fill") // hollow until it ships, like Vercel's mark
        case .cloud: ("icloud.and.arrow.up", "checkmark.icloud", "exclamationmark.icloud")
        case .dot: ("circle.dashed", "circle.fill", "exclamationmark.circle.fill")
        }
        switch state {
        case .failed: return failed
        case .ready, .canceled: return ready
        case .building, .waiting, nil: return building
        }
    }
}

struct Account: Codable, Identifiable, Hashable {
    var id = UUID()
    var label: String
    var provider: Provider
    /// When the token stops working, as the provider reports it. nil: never, or not known yet.
    var tokenExpires: Date?
    /// Last Vercel or Cloudflare expiry read, so it's asked about once every 12 hours (GitHub's is free).
    var tokenChecked: Date?
    /// The expiry already notified about, so a relaunch doesn't say it again. A new token's new date can.
    var expiryNotified: Date?
}

/// Token expiry: parsing what each provider reports, the 7-day warning and its wording. Pure, so
/// app/Tests/token-expiry-proof.py can check it. See docs/token-expiry.md.
enum TokenExpiry {
    static let window: TimeInterval = 7 * 86_400
    static let recheck: TimeInterval = 12 * 3600

    /// Expires within 7 days and hasn't yet. An expired token is the error path's job.
    static func isSoon(_ expires: Date?, now: Date) -> Bool {
        guard let expires else { return false }
        return expires > now && expires.timeIntervalSince(now) < window
    }

    /// Vercel and Cloudflare cost a call, so once every 12 hours; GitHub's rides on calls already made.
    static func due(_ account: Account, now: Date) -> Bool {
        account.provider == .github || account.tokenChecked.map { now.timeIntervalSince($0) >= recheck } ?? true
    }

    /// "today", "tomorrow", "in 3 days", by calendar day.
    static func relative(_ expires: Date, now: Date) -> String {
        let cal = Calendar.current
        let days = cal.dateComponents([.day], from: cal.startOfDay(for: now), to: cal.startOfDay(for: expires)).day ?? 0
        return days <= 0 ? "today" : days == 1 ? "tomorrow" : "in \(days) days"
    }

    /// "Dec 12", with the year when it isn't this year's.
    static func day(_ date: Date, now: Date) -> String {
        Calendar.current.isDate(date, equalTo: now, toGranularity: .year)
            ? date.formatted(.dateTime.month(.abbreviated).day())
            : date.formatted(.dateTime.month(.abbreviated).day().year())
    }

    /// Settings' line under the account. `warn`: within 7 days or already expired.
    static func settingsLine(_ expires: Date?, now: Date) -> (text: String, warn: Bool)? {
        guard let expires else { return nil }
        if expires <= now { return ("Token expired \(day(expires, now: now))", true) }
        if isSoon(expires, now: now) { return ("Token expires \(relative(expires, now: now))", true) }
        return ("Token expires \(expires.formatted(.dateTime.month(.abbreviated).day().year()))", false)
    }

    /// The menu's warning, nil unless it expires within 7 days.
    static func menuLine(_ account: Account, now: Date) -> String? {
        guard let expires = account.tokenExpires, isSoon(expires, now: now) else { return nil }
        return "\(account.provider.company) token for \(account.label) expires \(relative(expires, now: now))"
    }

    // MARK: GitHub: a header on every authenticated response, only when the token has an expiry

    /// "2026-12-24 19:07:53 UTC", or with an offset ("-0800"). nil for anything else.
    static func github(_ header: String) -> Date? {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "yyyy-MM-dd HH:mm:ss Z"
        let text = header.trimmingCharacters(in: .whitespaces)
        return formatter.date(from: text.hasSuffix(" UTC") ? String(text.dropLast(4)) + " +0000" : text)
    }

    /// What GitHub said last, per token: `.some(nil)` a response without the header (no expiry). In memory only.
    private static let seen = OSAllocatedUnfairLock<[Int: Date?]>(initialState: [:])

    static func noteGitHub(_ token: String, header: String?) {
        let value = header.map(github)
        if value == .some(nil) { return } // a header that doesn't parse says nothing, not "no expiry"
        seen.withLock { $0[token.hashValue] = .some(value ?? nil) }
    }

    static func seenGitHub(_ token: String) -> Date?? {
        seen.withLock { $0[token.hashValue] }
    }

    // MARK: Vercel: GET /v5/user/tokens/current

    struct VercelToken: Decodable {
        let token: Token
        struct Token: Decodable {
            /// Milliseconds, sent as a number or a numeric string.
            let expiresAt: Millis?
        }
        var expiry: Date? { token.expiresAt.map { Date(timeIntervalSince1970: $0.value / 1000) } }
    }

    struct Millis: Decodable {
        let value: Double
        init(from decoder: Decoder) throws {
            let c = try decoder.singleValueContainer()
            if let n = try? c.decode(Double.self) { value = n; return }
            guard let n = Double(try c.decode(String.self)) else {
                throw DecodingError.dataCorruptedError(in: c, debugDescription: "not a number")
            }
            value = n
        }
    }

    // MARK: Cloudflare: GET /user/tokens/verify, or /accounts/{id}/tokens/verify for an account-owned token

    struct CloudflareVerify: Decodable {
        let result: Result
        struct Result: Decodable {
            let status: String?
            let expires_on: String?
        }
        /// `.some(nil)` no expiry. Expired with no date can't say when: unknown.
        var expiry: Date?? {
            if let on = result.expires_on {
                guard let date = try? Date(on, strategy: .iso8601) else { return nil }
                return .some(date)
            }
            return result.status == "expired" ? nil : .some(nil)
        }
    }
}

/// Compared by severity so `max()` gives the menu bar state. Raw values are what the disk cache holds: never renumber.
enum DeployState: Int, Comparable, Codable {
    case canceled = 0, ready = 1, building = 2, failed = 3
    /// Held by a GitHub environment rule (required reviewers, a wait timer). Outranks ready but not an active build,
    /// so the icon only rocks while something really builds.
    case waiting = 4

    private var severity: Int {
        switch self {
        case .canceled: 0
        case .ready: 1
        case .waiting: 2
        case .building: 3
        case .failed: 4
        }
    }

    static func < (a: Self, b: Self) -> Bool { a.severity < b.severity }

    var label: String {
        switch self {
        case .canceled: "Canceled"
        case .ready: "Ready"
        case .building: "Building"
        case .failed: "Failed"
        case .waiting: "Waiting"
        }
    }

    var color: Color {
        switch self {
        case .canceled: .gray
        case .ready: .green
        case .building, .waiting: .orange
        case .failed: .red
        }
    }
}

extension Deploy {
    /// A failure worth a red icon. One from weeks ago, on a project you've moved on from, is history, not news.
    var isRecentFailure: Bool { state == .failed && Date.now.timeIntervalSince(createdAt) < 7 * 86_400 }
}

struct Deploy: Identifiable, Hashable, Codable {
    let id: String
    let provider: Provider
    let projectID: String
    let projectName: String
    let accountLabel: String
    /// Team or account the project lives in on the provider.
    let team: String
    let state: DeployState
    let isProduction: Bool
    let branch: String?
    let message: String?
    let createdAt: Date
    /// When the build itself started (the start `duration` counts from), for the time-left estimate.
    /// nil while it's still queued or setting up, so queue time never eats into the estimate.
    let startedAt: Date?
    /// Build duration once finished.
    let duration: TimeInterval?
    /// Deploy page on the provider dashboard.
    let url: URL?
    /// The deployed site itself.
    let siteURL: URL?
    let projectURL: URL?
    /// No build phase reported (a `wrangler deploy`): it just appears, already live.
    var isManual = false
    /// Full commit SHA when the provider knows it. Fly.io has no commit, so its release version (`v50`).
    var commit: String?
    /// Provider-reported diagnosis, when available. Older cached deployments omit this field.
    var failureDetail: String?
    var failureSignature: String?
    var workflows: [DeployWorkflow]?
    /// What a waiting deploy waits on ("Needs approval to deploy to production"), when the provider says. Older caches omit it.
    var waitingDetail: String?
    /// The token's user can approve the waiting deploy. nil when unknown.
    var canApprove: Bool?

    var shortCommit: String? { commit.map { String($0.prefix(7)) } }
}

/// "~40s left" for a building deploy, from that project's own recent build times. Pure, so
/// app/Tests/build-estimate-proof.py can call it directly.
enum BuildEstimate {
    /// One finished build, remembered across polls.
    struct Sample: Codable, Hashable {
        let id: String
        let createdAt: Date
        let duration: TimeInterval
    }

    enum Phase: Equatable {
        case left(TimeInterval)
        case almostDone
        /// Well past the usual time: show what's usual, not a countdown that has run out.
        case overdue(usual: TimeInterval)
    }

    static let kept = 10

    /// Adds the ready builds in `deploys` to what's remembered, deduped by id, newest 10 kept. Manual deploys have
    /// no build, and failed or canceled ones say nothing about how long a good build takes.
    static func merge(_ remembered: [Sample], _ deploys: [Deploy]) -> [Sample] {
        var byID: [String: Sample] = [:]
        for sample in remembered where sample.duration > 0 { byID[sample.id] = sample }
        for deploy in deploys where deploy.state == .ready && !deploy.isManual {
            guard let duration = deploy.duration, duration > 0 else { continue }
            byID[deploy.id] = Sample(id: deploy.id, createdAt: deploy.createdAt, duration: duration)
        }
        let newest = byID.values.sorted { $0.createdAt != $1.createdAt ? $0.createdAt > $1.createdAt : $0.id < $1.id }
        return Array(newest.prefix(kept))
    }

    /// The median build time, once there are at least 3 builds to go on.
    static func typical(_ samples: [Sample]) -> TimeInterval? {
        guard samples.count >= 3 else { return nil }
        let sorted = samples.map(\.duration).sorted()
        let mid = sorted.count / 2
        return sorted.count.isMultiple(of: 2) ? (sorted[mid - 1] + sorted[mid]) / 2 : sorted[mid]
    }

    /// Where a building deploy is against its usual time. Elapsed counts from `startedAt`, the same start each
    /// provider's `duration` uses, not `createdAt` (the visible timer, which includes time in the queue).
    /// `resumedAt`: when it went back to building after waiting for approval, which GitHub's start doesn't move for.
    static func phase(_ deploy: Deploy, typical: TimeInterval?, at now: Date, resumedAt: Date? = nil) -> Phase? {
        guard deploy.state == .building, let typical, let started = deploy.startedAt else { return nil }
        let left = typical - since(started, at: now, resumedAt: resumedAt)
        if left >= 10 { return .left(left) }
        let over = -left
        if over > typical * 0.5 && over >= 30 { return .overdue(usual: typical) }
        return .almostDone
    }

    /// A build that hung (queued behind a concurrency limit, waiting for a runner, never finishing), for its one
    /// notification. With a usual time: 2x it and at least 10 minutes over, counted like `phase`. Without one, or
    /// before the build has started: 30 minutes since it was created. Both count from a resume after approval.
    struct Stuck: Equatable {
        let elapsed: TimeInterval
        /// The median it's measured against; nil on the 30-minute rule.
        let usual: TimeInterval?
        /// No build start yet: it never left the queue.
        let queued: Bool

        /// "Building 14m, usually 2m." / "Building 32m." / "Queued for 32m."
        var text: String {
            if queued { return "Queued for \(short(elapsed))." }
            return usual.map { "Building \(short(elapsed)), usually \(short($0))." } ?? "Building \(short(elapsed))."
        }
    }

    static let stuckWithoutEstimate: TimeInterval = 30 * 60

    static func stuck(_ deploy: Deploy, typical: TimeInterval?, at now: Date, resumedAt: Date? = nil) -> Stuck? {
        guard deploy.state == .building else { return nil }
        if let typical, let started = deploy.startedAt {
            let elapsed = since(started, at: now, resumedAt: resumedAt)
            return elapsed >= max(2 * typical, typical + 600) ? Stuck(elapsed: elapsed, usual: typical, queued: false) : nil
        }
        let elapsed = since(deploy.createdAt, at: now, resumedAt: resumedAt)
        return elapsed >= stuckWithoutEstimate ? Stuck(elapsed: elapsed, usual: nil, queued: deploy.startedAt == nil) : nil
    }

    /// Time since `start`, or since it went back to building after an approval wait when that's later.
    private static func since(_ start: Date, at now: Date, resumedAt: Date?) -> TimeInterval {
        max(0, now.timeIntervalSince(max(start, resumedAt ?? start)))
    }

    /// The row's text after "building 1:23 · ".
    static func rowText(_ phase: Phase) -> String {
        switch phase {
        case .left(let left): "~\(short(left)) left"
        case .almostDone: "almost done"
        case .overdue(let usual): "usually \(short(usual))"
        }
    }

    /// The headline's text after "Not yet. 1 building, ".
    static func headlineText(_ phase: Phase) -> String {
        switch phase {
        case .left(let left): "about \(short(left)) left"
        case .almostDone: "almost done"
        case .overdue(let usual): "usually takes \(short(usual))"
        }
    }

    /// VoiceOver's version of the row text.
    static func spoken(_ phase: Phase) -> String {
        switch phase {
        case .left(let left): "about \(spoken(left)) left"
        case .almostDone: "almost done"
        case .overdue(let usual): "taking longer than usual, usually \(spoken(usual))"
        }
    }

    /// "40s" in 10s steps under a minute, whole minutes above, hours and minutes past an hour ("1h 20m").
    private static func short(_ time: TimeInterval) -> String {
        if time < 55 { return "\(tens(time))s" }
        let m = minutes(time)
        return m < 60 ? "\(m)m" : m % 60 == 0 ? "\(m / 60)h" : "\(m / 60)h \(m % 60)m"
    }

    private static func spoken(_ time: TimeInterval) -> String {
        if time < 55 { return "\(tens(time)) seconds" }
        let m = minutes(time)
        return m == 1 ? "1 minute" : "\(m) minutes"
    }

    private static func tens(_ time: TimeInterval) -> Int { max(10, Int((time / 10).rounded()) * 10) }
    private static func minutes(_ time: TimeInterval) -> Int { max(1, Int((time / 60).rounded())) }
}

struct DeployWorkflow: Identifiable, Hashable, Codable {
    let id: Int
    let name: String
    let state: DeployState
    let detail: String
    let attempt: Int
    let url: URL?
}

struct DeployFilter {
    var query = ""
    var provider: Provider?
    var state: DeployState?

    func matches(_ deploy: Deploy) -> Bool {
        guard provider == nil || provider == deploy.provider,
              state == nil || state == deploy.state else { return false }
        let fields = [deploy.projectName, deploy.team, deploy.accountLabel, deploy.branch ?? "",
                      deploy.commit ?? "", deploy.message ?? "", deploy.failureDetail ?? "", deploy.waitingDetail ?? "", deploy.provider.name, deploy.provider.rawValue]
            + (deploy.workflows ?? []).map(\.name)
        return query.split(whereSeparator: \.isWhitespace).allSatisfy { term in
            fields.contains { $0.localizedCaseInsensitiveContains(String(term)) }
        }
    }
}

struct Project: Identifiable, Hashable, Codable {
    let id: String
    let name: String
    let accountID: UUID
    let teamID: String
    let team: String
    /// What Settings groups by. Defaults to the team; GitHub groups repos by owner.
    var groupID = ""
    /// Last push or similar, for "recently active" when there are no deploys yet.
    var activity: Date?
    /// Newest first. Always includes the current production deploy when there is one.
    var latest: [Deploy]

    var group: String { groupID.isEmpty ? teamID : groupID }
    var lastActive: Date? { latest.first?.createdAt ?? activity }
}

enum AppError: LocalizedError {
    case http(Int, Provider)
    case keychain
    case accountRemoved
    case incompleteValidation

    /// The token lacks access, as opposed to a network blip or a 429/5xx worth retrying.
    var isAuth: Bool {
        if case .http(let code, _) = self { return [400, 401, 403].contains(code) }
        return false
    }

    var isRateLimit: Bool {
        if case .http(429, _) = self { return true }
        return false
    }

    /// What the menu says: a rejected token whose stored expiry has passed says so, by date.
    func message(tokenExpires: Date?, now: Date = .now) -> String {
        if isAuth, case .http(_, let p) = self, let tokenExpires, tokenExpires <= now {
            return "\(p.company) token expired on \(TokenExpiry.day(tokenExpires, now: now)). Replace it in Settings."
        }
        return errorDescription ?? ""
    }

    var errorDescription: String? {
        switch self {
        case .http(401, let p), .http(403, let p), .http(400, let p): "\(p.name) rejected the token. Check its permissions or make a new one."
        case .http(429, let p): "\(p.name) is rate limiting. Trying again in a minute."
        case .http(let code, let p) where (500...599).contains(code): "\(p.name) is having trouble (\(code)). Checking again on the next poll."
        case .http(let code, let p): "\(p.name) returned an unexpected \(code)."
        case .keychain: "Couldn't save the token to Keychain."
        case .accountRemoved: "This account is no longer available."
        case .incompleteValidation: "Couldn't fully check this token. Try again when the provider is available."
        }
    }
}

extension String {
    var nilIfEmpty: String? { isEmpty ? nil : self }
}
