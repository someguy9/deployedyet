import Foundation

/// Every app in every Fly.io organization the token can see, each with its newest 5 releases: one GraphQL request per
/// refresh, whatever is picked. See docs/fly.md.
struct FlyClient: ProviderClient {
    let token: String

    // `releases`, not `releasesUnprocessed`: only Release has `metadata` (flyctl's error). Its `inProgress` is deprecated,
    // so not asked for: a removed field would fail the whole query, and `status` says the same.
    // ponytail: one page of 200 apps per organization; an org with more is reported unreachable (its picks stay from
    // the cache, and monitoring says so) rather than silently losing apps. Add `after` cursors if anyone outgrows it.
    static let query = """
        query { organizations { nodes { slug name type apps(first: 200) { pageInfo { hasNextPage } nodes { name hostname \
        releases(first: 5) { nodes { id version status description reason createdAt updatedAt user { name } metadata } } } } } } }
        """

    func projects(account: Account, teams: Set<String>, discover: Bool) async throws -> (projects: [Project], unreachable: [TeamRef], rateLimited: Bool) {
        let response = try await read()
        let orgs = try response.organizations()
        let unreachable = Self.unreachable(orgs, teams: teams, partial: response.partial)
        return (orgs.filter { discover || teams.contains($0.slug) }.flatMap { $0.projects(account: account) }, unreachable, false)
    }

    /// Picked organizations that didn't come back whole: no app list, an app or its releases nulled (a GraphQL error
    /// one level down), or more apps than one page. The Store keeps their cached apps and says they couldn't be read.
    /// A picked organization that's simply absent counts only when the answer was partial (errors, or a nulled
    /// organization); absent from a clean answer, the token can't see it any more (left it, or a narrower token
    /// replaced a wider one), so it's gone, like a Vercel team or Cloudflare account that drops out of the list.
    static func unreachable(_ orgs: [FlyOrg], teams: Set<String>, partial: Bool) -> [TeamRef] {
        let whole = orgs.filter { org in
            guard let apps = org.apps?.nodes, org.apps?.pageInfo?.hasNextPage != true else { return false }
            return apps.allSatisfy { $0.value?.releases?.nodes != nil }
        }
        let returned = Set(orgs.map(\.slug))
        let names = Dictionary(orgs.map { ($0.slug, $0.name) }, uniquingKeysWith: { a, _ in a })
        return teams.subtracting(whole.map(\.slug)).filter { partial || returned.contains($0) }.sorted()
            .map { TeamRef(id: $0, name: names[$0] ?? $0) }
    }

    /// The organization's name. A read-only token's viewer has no name, and it sees one organization; a user token
    /// sees several, and its personal one carries the user's name.
    func suggestedLabel() async throws -> String {
        Self.label(try await read().organizations())
    }

    static func label(_ orgs: [FlyOrg]) -> String {
        (orgs.count == 1 ? orgs.first : orgs.first { $0.type == "PERSONAL" } ?? orgs.first)?.name ?? Provider.fly.name
    }

    /// Fly.io doesn't report it through the API (it sits inside the macaroon), so nothing is shown.
    func tokenExpiry(teams: [String]) async -> Date?? { nil }

    private func read() async throws -> FlyResponse {
        let body = try JSONEncoder().encode(["query": Self.query])
        return try await getJSON("https://api.fly.io", "/graphql", [:], token: token, provider: .fly, body: body)
    }
}

/// A GraphQL error that isn't about the token. Not an auth error, so it's retried on the next poll like a 5xx.
struct FlyError: LocalizedError {
    let message: String
    var errorDescription: String? { "Fly.io said: \(message)" }
}

// MARK: - Wire format

/// GraphQL answers 200 even for a bad token: `{"errors":[{"extensions":{"code":"UNAUTHORIZED"}}],"data":null}`.
struct FlyResponse: Decodable {
    let data: Payload?
    let errors: [GraphQLError]?
    struct Payload: Decodable { let organizations: Connection<FlyOrg>? }
    struct GraphQLError: Decodable {
        let message: String?
        let extensions: Extensions?
        struct Extensions: Decodable { let code: String? }
    }

    /// Some of it is missing: GraphQL reported errors, or an organization came back null.
    var partial: Bool { !(errors ?? []).isEmpty || (data?.organizations?.nodes ?? []).contains { $0.value == nil } }

    /// What came back, even next to errors about some part of it; a bad token is a 401 like everywhere else.
    func organizations() throws -> [FlyOrg] {
        if let orgs = data?.organizations { return orgs.values }
        if errors?.contains(where: { $0.extensions?.code == "UNAUTHORIZED" }) == true { throw AppError.http(401, .fly) }
        throw FlyError(message: errors?.compactMap(\.message).first ?? "an empty answer")
    }
}

/// A GraphQL connection. A node that doesn't decode is dropped, not the whole list.
struct Connection<T: Decodable>: Decodable {
    let nodes: [Lossy<T>]?
    let pageInfo: PageInfo?
    struct PageInfo: Decodable { let hasNextPage: Bool? }
    var values: [T] { nodes?.compactMap(\.value) ?? [] }
}

/// An organization is the app's "team"; its slug is the team id.
struct FlyOrg: Decodable {
    let slug: String
    let name: String
    let type: String?
    let apps: Connection<FlyApp>?

    func projects(account: Account, now: Date = .now) -> [Project] {
        (apps?.values ?? []).map { $0.project(org: self, account: account, now: now) }
    }
}

struct FlyApp: Decodable {
    let name: String // unique across Fly.io
    let hostname: String?
    let releases: Connection<FlyRelease>?

    func project(org: FlyOrg, account: Account, now: Date) -> Project {
        let newest = (releases?.values ?? []).sorted { $0.created != $1.created ? $0.created > $1.created : ($0.version ?? 0) > ($1.version ?? 0) }
        let deploys = newest.enumerated().map { i, release in
            release.deploy(app: self, org: org, account: account, superseded: i > 0, now: now)
        }
        return Project(id: "fly-app:\(name)", name: name, accountID: account.id, teamID: org.slug, team: org.name, latest: deploys)
    }
}

struct FlyRelease: Decodable {
    let id: String
    let version: Int?
    let status: String?
    let description: String?
    let reason: String?
    let createdAt: String?
    let updatedAt: String?
    let user: User?
    let metadata: Metadata?
    struct User: Decodable { let name: String? }

    /// `{"post_deployment_info":{"flyctl_version":"…","error":"…"}}` on a failed release. It's free-form JSON, so
    /// anything else (a JSON string of it, a number, another shape) decodes to no error instead of failing the read.
    struct Metadata: Decodable {
        let error: String?
        private struct Shape: Decodable {
            let post_deployment_info: Info?
            struct Info: Decodable { let error: String? }
        }
        init(from decoder: Decoder) throws {
            let c = try decoder.singleValueContainer()
            let shape = (try? c.decode(Shape.self))
                ?? (try? c.decode(String.self)).flatMap { try? JSONDecoder().decode(Shape.self, from: Data($0.utf8)) }
            error = shape?.post_deployment_info?.error
        }
    }

    var created: Date { createdAt.flatMap { try? Date($0, strategy: .iso8601) } ?? .distantPast }

    /// flyctl creates a release, marks it `running` while machines roll over, then sets exactly one of complete, failed
    /// or interrupted (Ctrl-C). A `running` release that flyctl never closed (killed, offline) would build forever, so
    /// a newer release or 2 hours ends it as canceled. An unknown or missing status is canceled too: grey, never
    /// polled at 5s, never a notification.
    func state(superseded: Bool, now: Date) -> DeployState {
        switch status {
        case "complete": return .ready
        case "failed": return .failed
        case "interrupted": return .canceled
        default:
            guard status == "running" || status == "pending" else { return .canceled }
            return superseded || now.timeIntervalSince(created) > 2 * 3600 ? .canceled : .building
        }
    }

    /// flyctl's error from the metadata, else Fly's reason: the first line with text, tidied and capped like Vercel's.
    var failureDetail: String? {
        func line(_ text: String?) -> String? {
            text?.split(whereSeparator: \.isNewline).lazy.map { VercelClient.tidy(String($0)) }.first { !$0.isEmpty }
        }
        return line(metadata?.error) ?? line(reason)
    }

    /// Fly.io has no commit message: who released it, and what Fly calls it when that's more than "Release".
    var summary: String? {
        let what = description?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let who = user?.name?.trimmingCharacters(in: .whitespacesAndNewlines).nilIfEmpty
        let generic = what.isEmpty || what == "Release"
        guard let who else { return generic ? nil : what }
        return "\(generic ? "Deploy" : what) by \(who)"
    }

    func deploy(app: FlyApp, org: FlyOrg, account: Account, superseded: Bool, now: Date) -> Deploy {
        let state = state(superseded: superseded, now: now)
        let page = URL(string: "https://fly.io/apps/\(app.name)") // what `fly dashboard` opens
        let finished = updatedAt.flatMap { try? Date($0, strategy: .iso8601) }
        return Deploy(
            id: id,
            provider: .fly,
            projectID: "fly-app:\(app.name)",
            projectName: app.name,
            accountLabel: account.label,
            team: org.name,
            state: state,
            isProduction: true, // every Fly.io release is production; there are no previews
            branch: nil,
            message: summary,
            createdAt: created,
            startedAt: created, // the image is built before the release exists: this times the rollout
            duration: state == .ready ? finished.map { $0.timeIntervalSince(created) }.flatMap { $0 > 0 ? $0 : nil } : nil,
            url: page,
            siteURL: app.hostname?.nilIfEmpty.flatMap { URL(string: "https://\($0)") },
            projectURL: page,
            commit: version.map { "v\($0)" },
            failureDetail: state == .failed ? failureDetail : nil
        )
    }
}
