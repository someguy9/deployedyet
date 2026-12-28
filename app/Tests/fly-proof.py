#!/usr/bin/env python3
"""Fly.io releases: compile the production FlyClient with synthetic GraphQL answers shaped like the real
`POST https://api.fly.io/graphql` (organizations -> apps -> releases) and check every rule.

Models.swift + VercelClient.swift (for `tidy`) + FlyClient.swift in one program, plus Store's `post` with notifications
captured, never delivered. A URLProtocol stub answers URLSession.shared, so the client's real request (POST, JSON body,
`Bearer` header) and error mapping run too. Covers: decoding orgs, apps and releases; the status mapping (complete,
failed, interrupted, running, pending, unknown or missing, a superseded or 2-hour-old running release); the failure
detail from the metadata's flyctl error, the reason fallback, and null or odd metadata; a 200 UNAUTHORIZED answer as
a 401; 429; multiple orgs and the team filter; a missing hostname; the label suggestion; search and the notification.

DEPLOYEDYET_SOURCES points at another Sources folder (e.g. a deliberately broken copy) to show the checks fail there.
FLY_TOKEN_FILE (a file holding a token) instead runs the real client once against api.fly.io, read-only, and prints
only counts and states.
"""
from pathlib import Path
import os
import subprocess
import tempfile

root = Path(os.environ.get('DEPLOYEDYET_SOURCES') or Path(__file__).resolve().parents[2] / 'app/Sources')
store_source = (root / 'Store.swift').read_text()

def extract(start, text=store_source):
    pos = text.index(start)
    brace = text.index('{', pos)
    depth, end = 1, brace + 1
    while depth:
        depth += (text[end] == '{') - (text[end] == '}')
        end += 1
    return text[pos:end]

post = extract('private func post(').replace('private ', '').replace('UNUserNotificationCenter.current().add(', 'fixtureAdd(')
notification = extract('enum DeployNotification')
models = (root / 'Models.swift').read_text()
models = models.replace(extract('func client(token:', models), '')
vercel = (root / 'VercelClient.swift').read_text()
fly = (root / 'FlyClient.swift').read_text()

fixture = r'''
import SwiftUI
import UserNotifications

var delivered: [UNNotificationRequest] = []
func fixtureAdd(_ request: UNNotificationRequest) { delivered.append(request) }
final class FixtureStore { __POST__ }
__NOTIFICATION__

/// Answers URLSession.shared with whatever `Stub.answer` holds, and remembers the request.
final class Stub: URLProtocol {
    nonisolated(unsafe) static var answer: (status: Int, body: String) = (200, "{}")
    nonisolated(unsafe) static var seen: [URLRequest] = []
    nonisolated(unsafe) static var bodies: [Data] = []
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        Stub.seen.append(request)
        if let stream = request.httpBodyStream {
            stream.open()
            var data = Data()
            var buffer = [UInt8](repeating: 0, count: 4096)
            while stream.hasBytesAvailable { let n = stream.read(&buffer, maxLength: buffer.count); if n <= 0 { break }; data.append(buffer, count: n) }
            stream.close()
            Stub.bodies.append(data)
        } else { Stub.bodies.append(request.httpBody ?? Data()) }
        let response = HTTPURLResponse(url: request.url!, statusCode: Stub.answer.status, httpVersion: nil, headerFields: [:])!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(Stub.answer.body.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}

@main struct Proof {
    static func main() async throws {
        setvbuf(stdout, nil, _IONBF, 0)
        if let file = ProcessInfo.processInfo.environment["FLY_TOKEN_FILE"] { return try await live(file) }
        let now = Date()
        func check(_ ok: @autoclosure () -> Bool, _ message: String) { if !ok() { print("FAIL \(message)"); exit(1) }; print("PASS \(message)") }
        let iso = { (minutesAgo: Double) in now.addingTimeInterval(-minutesAgo * 60).formatted(.iso8601) }
        let account = Account(label: "Fixture", provider: .fly)

        // MARK: the provider
        let p = Provider.fly
        check(p.name == "Fly.io" && p.apiHost == "api.fly.io" && p.logo == "logo-fly" && p.teamNoun == "organization" && p.company == "Fly.io",
              "Fly.io: name, API host, logo, team noun")
        check(Provider(rawValue: "fly") == .fly && Provider.allCases.contains(.fly), "stored and sent as `fly`, listed with the others")
        check(p.tokenHelp.contains("fly tokens create readonly") && p.tokenURL.host == "fly.io", "token help names the read-only token command")
        let saved = try JSONDecoder().decode(Account.self, from: try JSONEncoder().encode(account))
        check(saved.provider == .fly, "an account round-trips through Codable")

        // MARK: one answer shaped like the real one: two orgs, apps with and without hostnames and releases
        func release(_ id: String, _ version: Int, _ status: String?, minutesAgo: Double, took: Double = 0.5,
                     description: String = "Release", reason: String = "", user: String? = "Ada Lovelace", metadata: String = "null") -> String {
            let s = status.map { "\"\($0)\"" } ?? "null"
            let u = user.map { "{\"name\":\"\($0)\"}" } ?? "null"
            return """
            {"id":"\(id)","version":\(version),"status":\(s),"description":"\(description)","reason":"\(reason)",\
            "createdAt":"\(iso(minutesAgo))","updatedAt":"\(iso(minutesAgo - took))","user":\(u),"metadata":\(metadata)}
            """
        }
        let failedMeta = #"{"build_info":{"build_id":"b1"},"post_deployment_info":{"flyctl_version":"0.3.200","error":"\n\u001b[31mfailed to update machine 3d8d1: timeout reached waiting for health checks\u001b[0m\nsee fly logs"}}"#
        let answer = """
        {"data":{"organizations":{"nodes":[
          {"slug":"personal","name":"Ada Lovelace","type":"PERSONAL","apps":{"nodes":[
            {"name":"recorder","status":"deployed","hostname":"recorder.fly.dev","releases":{"nodes":[
              \(release("r_old", 49, "complete", minutesAgo: 600)),
              \(release("r_new", 50, "complete", minutesAgo: 5, took: 0.5)),
              \(release("r_mid", 48, "complete", minutesAgo: 900))]}},
            {"name":"worker","status":"pending","hostname":null,"releases":{"nodes":[]}},
            {"status":"broken, no name"}
          ]}},
          {"slug":"acme","name":"Acme","type":"SHARED","apps":{"nodes":[
            {"name":"api","status":"deployed","hostname":"api.acme.dev","releases":{"nodes":[
              \(release("r_fail", 12, "failed", minutesAgo: 3, metadata: failedMeta)),
              {"id":"r_broken","version":"not a number"},
              \(release("r_prev", 11, "complete", minutesAgo: 60))]}},
            {"name":"web","status":"deployed","hostname":"","releases":{"nodes":[
              \(release("r_run", 7, "running", minutesAgo: 1, user: nil))]}}
          ]}}
        ]}}}
        """
        let orgs = try JSONDecoder().decode(FlyResponse.self, from: Data(answer.utf8)).organizations()
        check(orgs.map(\.slug) == ["personal", "acme"], "two organizations decode")
        let projects = orgs.flatMap { $0.projects(account: account, now: now) }
        check(projects.map(\.name) == ["recorder", "worker", "api", "web"], "an app that doesn't decode is dropped, the rest kept (\(projects.map(\.name)))")
        let byName = Dictionary(uniqueKeysWithValues: projects.map { ($0.name, $0) })
        let recorder = byName["recorder"]!, worker = byName["worker"]!, api = byName["api"]!, web = byName["web"]!
        check(recorder.id == "fly-app:recorder" && recorder.teamID == "personal" && recorder.team == "Ada Lovelace" && api.teamID == "acme" && api.team == "Acme",
              "project id, organization slug as team id, organization name as team")
        check(recorder.latest.map(\.id) == ["r_new", "r_old", "r_mid"], "releases newest first (\(recorder.latest.map(\.id)))")
        check(api.latest.map(\.id) == ["r_fail", "r_prev"], "a release that doesn't decode is dropped")
        check(worker.latest.isEmpty && worker.lastActive == nil, "an app with no releases has no deploys and no activity (not auto-picked)")

        let live = recorder.latest[0]
        check(live.state == .ready && live.provider == .fly && live.isProduction && live.branch == nil, "complete: ready, production, no branch")
        check(live.commit == "v50" && live.shortCommit == "v50", "the release version stands in for the commit: \(live.shortCommit ?? "nil")")
        check(live.message == "Deploy by Ada Lovelace", "the row says who released it: \(live.message ?? "nil")")
        check(live.url?.absoluteString == "https://fly.io/apps/recorder" && live.projectURL == live.url, "deploy and project open fly.io/apps/<app>")
        check(live.siteURL?.absoluteString == "https://recorder.fly.dev", "site from the hostname")
        check(abs((live.duration ?? 0) - 30) < 1 && live.startedAt == live.createdAt, "rollout time from createdAt to updatedAt (\(live.duration ?? -1))")
        check(web.latest[0].siteURL == nil && byName["worker"]!.latest.isEmpty, "an empty or missing hostname: no site link")

        // MARK: status mapping
        func state(_ status: String?, minutesAgo: Double = 1, superseded: Bool = false) -> DeployState {
            let r = try! JSONDecoder().decode(FlyRelease.self, from: Data(release("x", 1, status, minutesAgo: minutesAgo).utf8))
            return r.state(superseded: superseded, now: now)
        }
        check(state("complete") == .ready && state("failed") == .failed && state("interrupted") == .canceled, "complete, failed, interrupted")
        check(state("running") == .building && state("pending") == .building, "running and pending build")
        check(state("something_new") == .canceled && state(nil) == .canceled, "an unknown or missing status, not in progress: canceled (never polled, never notified)")
        check(state("running", superseded: true) == .canceled, "a running release with a newer one after it: canceled")
        check(state("running", minutesAgo: 119) == .building && state("running", minutesAgo: 121) == .canceled, "a running release older than 2 hours: canceled")
        check(web.latest[0].state == .building && web.latest[0].duration == nil, "the app's newest running release builds, no duration yet")
        let superseded = """
        {"name":"jobs","hostname":"jobs.fly.dev","releases":{"nodes":[\(release("j2", 2, "complete", minutesAgo: 2)),\(release("j1", 1, "running", minutesAgo: 20))]}}
        """
        let jobs = try JSONDecoder().decode(FlyApp.self, from: Data(superseded.utf8)).project(org: orgs[0], account: account, now: now)
        check(jobs.latest.map(\.state) == [.ready, .canceled], "a release flyctl never closed ends once a newer one exists: \(jobs.latest.map(\.state))")

        // MARK: failure detail
        let failed = api.latest[0]
        check(failed.state == .failed && failed.failureDetail == "failed to update machine 3d8d1: timeout reached waiting for health checks",
              "flyctl's error: first line with text, ANSI stripped: \(failed.failureDetail ?? "nil")")
        check(failed.duration == nil, "no duration on a failed release")
        func detail(_ metadata: String, reason: String = "", status: String = "failed") -> String? {
            let r = try! JSONDecoder().decode(FlyRelease.self, from: Data(release("d", 1, status, minutesAgo: 1, reason: reason, metadata: metadata).utf8))
            return r.deploy(app: try! JSONDecoder().decode(FlyApp.self, from: Data(#"{"name":"a"}"#.utf8)), org: orgs[0], account: account, superseded: false, now: now).failureDetail
        }
        check(detail("null", reason: "health checks failing") == "health checks failing", "no metadata: the reason")
        check(detail("null") == nil, "no metadata, empty reason: no detail")
        check(detail(#"{"post_deployment_info":{"flyctl_version":"0.3.200"}}"#, reason: "x") == "x", "metadata without an error: the reason")
        check(detail(#"{"post_deployment_info":{"error":{"nested":true}}}"#, reason: "x") == "x", "an error that isn't text: the reason")
        check(detail(#"{"post_deployment_info":{"error":"  \n  "}}"#, reason: "x") == "x", "a blank error: the reason")
        check(detail(#""{\"post_deployment_info\":{\"error\":\"from a string\"}}""#) == "from a string", "metadata sent as a JSON string still reads")
        check(detail("42", reason: "r") == "r" && detail(#"[1,2]"#, reason: "r") == "r" && detail(#""plain text""#, reason: "r") == "r"
              && detail(#"{"other":"shape"}"#, reason: "r") == "r", "a number, an array, plain text or another shape: never fails the read")
        let long = String(repeating: "machine update failed ", count: 12)
        check(detail("{\"post_deployment_info\":{\"error\":\"\(long)\"}}")?.count == 160, "capped at 160 characters like Vercel's")
        check(detail(failedMeta, status: "complete") == nil && detail(failedMeta, status: "interrupted") == nil, "only a failed release shows a detail")

        // MARK: what the row says
        func summary(_ description: String, _ user: String?) -> String? {
            try! JSONDecoder().decode(FlyRelease.self, from: Data(release("s", 1, "complete", minutesAgo: 1, description: description, user: user).utf8)).summary
        }
        check(summary("Release", "Ada") == "Deploy by Ada" && summary("", "Ada") == "Deploy by Ada", "a plain release: who released it")
        check(summary("Reverted to version 49", "Ada") == "Reverted to version 49 by Ada", "Fly's own description when it says more")
        check(summary("Release", nil) == nil && summary("Scaled", nil) == "Scaled", "no user: the description, or nothing")

        // MARK: search and the notification
        check(DeployFilter(query: "v50").matches(live) && DeployFilter(query: "fly").matches(live) && DeployFilter(query: "health checks").matches(failed),
              "search finds the version, the provider and the failure")
        check(DeployFilter(provider: .fly).matches(live) && !DeployFilter(provider: .vercel).matches(live), "the provider filter")
        FixtureStore().post(failed)
        check(delivered.last?.content.body == "failed to update machine 3d8d1: timeout reached waiting for health checks\nDeploy by Ada Lovelace",
              "the failure notification leads with flyctl's error: \(delivered.last?.content.body ?? "nil")")
        FixtureStore().post(live)
        check(delivered.last?.content.body == "Deploy by Ada Lovelace" && delivered.last?.content.categoryIdentifier == DeployNotification.liveCategory,
              "the live notification, with Open Site")

        // MARK: labels
        check(FlyClient.label(orgs) == "Ada Lovelace" && FlyClient.label(orgs.reversed()) == "Ada Lovelace", "several organizations: the personal one's name, wherever it is")
        check(FlyClient.label([orgs[1]]) == "Acme", "a read-only token's one organization: its name")
        let shared = try JSONDecoder().decode([FlyOrg].self, from: Data(#"[{"slug":"a","name":"Alpha"},{"slug":"b","name":"Beta"}]"#.utf8))
        check(FlyClient.label(shared) == "Alpha" && FlyClient.label([]) == "Fly.io", "no personal one: the first; none: Fly.io")

        // MARK: errors in a 200
        func thrown(_ body: String) -> Error? {
            do { _ = try JSONDecoder().decode(FlyResponse.self, from: Data(body.utf8)).organizations(); return nil } catch { return error }
        }
        let unauthorized = #"{"errors":[{"message":"You must be authenticated to view this.","extensions":{"code":"UNAUTHORIZED"}}],"data":null}"#
        let auth = thrown(unauthorized) as? AppError
        check(auth?.isAuth == true && auth?.errorDescription == "Fly.io rejected the token. Check its permissions or make a new one.", "UNAUTHORIZED in a 200: the same error as a 401")
        let other = thrown(#"{"errors":[{"message":"Something broke"}],"data":null}"#)
        check(other is FlyError && (other as? AppError)?.isAuth != true && other?.localizedDescription == "Fly.io said: Something broke", "another GraphQL error: not a token problem")
        check(thrown(#"{"data":{"organizations":{"nodes":[]}},"errors":[{"message":"one app hidden","extensions":{"code":"UNAUTHORIZED"}}]}"#) == nil,
              "errors next to data: the data is used")

        // MARK: the real request, through URLSession.shared
        URLProtocol.registerClass(Stub.self)
        let client = FlyClient(token: "FlyV1 fm2_fixture")
        Stub.answer = (200, answer)
        let all = try await client.projects(account: account, teams: [], discover: true)
        let request = Stub.seen.last!
        let sent = try JSONSerialization.jsonObject(with: Stub.bodies.last!) as? [String: String]
        check(request.url?.absoluteString == "https://api.fly.io/graphql" && request.httpMethod == "POST", "POST to api.fly.io/graphql")
        check(request.value(forHTTPHeaderField: "Authorization") == "Bearer FlyV1 fm2_fixture" && request.value(forHTTPHeaderField: "Content-Type") == "application/json",
              "Bearer with the token as pasted, JSON body")
        check(sent?["query"] == FlyClient.query && FlyClient.query.contains("releases(first: 5)") && FlyClient.query.contains("metadata") && !FlyClient.query.contains("mutation"),
              "the body is the read-only query")
        check(all.projects.count == 4 && all.unreachable.isEmpty && !all.rateLimited, "discovery lists every app")
        let picked = try await client.projects(account: account, teams: ["acme"], discover: false)
        check(picked.projects.map(\.name) == ["api", "web"] && Stub.seen.count == 2, "a poll keeps only picked organizations, still one request")
        check(picked.unreachable.isEmpty, "a picked organization that came back whole: reachable")
        let gone = try await client.projects(account: account, teams: ["acme", "gone"], discover: false)
        check(gone.unreachable.isEmpty && gone.projects.map(\.name) == ["api", "web"], "a picked organization absent from a clean answer: gone, not an error forever (token replaced or org left)")
        Stub.answer = (200, #"{"data":{"organizations":{"nodes":[{"slug":"acme","name":"Acme","apps":{"nodes":[]}}]}},"errors":[{"message":"timeout"}]}"#)
        let erred = try await client.projects(account: account, teams: ["acme", "personal"], discover: false)
        check(erred.unreachable.map(\.id) == ["personal"], "a picked organization absent from an answer with errors: unreachable")
        Stub.answer = (200, #"{"data":{"organizations":{"nodes":[null,{"slug":"acme","name":"Acme","apps":{"nodes":[]}}]}}}"#)
        let nullOrg = try await client.projects(account: account, teams: ["acme", "personal"], discover: false)
        check(nullOrg.unreachable.map(\.id) == ["personal"], "a null organization with no errors listed: still partial, the absent one is unreachable")
        Stub.answer = (200, #"{"data":{"organizations":{"nodes":[{"slug":"acme","name":"Acme","apps":{"nodes":[{"name":"api","releases":null}]}},{"slug":"sub","name":"Sub","apps":{"nodes":[null]}}]}},"errors":[{"message":"timeout"}]}"#)
        let deeper = try await client.projects(account: account, teams: ["acme", "sub"], discover: false)
        check(deeper.unreachable.map(\.name) == ["Acme", "Sub"], "an app's releases or an app nulled by an error: its organization is unreachable (\(deeper.unreachable.map(\.name)))")
        Stub.answer = (200, #"{"data":{"organizations":{"nodes":[null,{"slug":"acme","name":"Acme","apps":{"nodes":[]}}]}},"errors":[{"message":"timeout","path":["organizations","nodes",0]}]}"#)
        let nulled = try await client.projects(account: account, teams: ["personal", "acme"], discover: false)
        check(nulled.unreachable.map(\.id) == ["personal"] && nulled.unreachable[0].name == "personal", "an organization nulled by a GraphQL error: unreachable by slug")
        Stub.answer = (200, #"{"data":{"organizations":{"nodes":[{"slug":"big","name":"Big","apps":{"pageInfo":{"hasNextPage":true},"nodes":[]}},{"slug":"odd","name":"Odd","apps":null}]}}}"#)
        let partial = try await client.projects(account: account, teams: ["big", "odd"], discover: false)
        check(partial.unreachable.map(\.name) == ["Big", "Odd"], "more apps than one page, or no app list: unreachable, named (\(partial.unreachable.map(\.name)))")
        check(FlyClient.query.contains("apps(first: 200)") && FlyClient.query.contains("hasNextPage"), "apps are asked for in pages of 200 with hasNextPage")
        check(Provider.fly.tokenURL.absoluteString.contains("tokens-create-readonly"), "the token link points at read-only tokens, not full-access personal tokens")
        Stub.answer = (200, answer)
        let suggested = try await client.suggestedLabel()
        check(suggested == "Ada Lovelace", "suggestedLabel through the client")
        let expiry = await client.tokenExpiry(teams: ["acme"])
        check(expiry == nil && Stub.seen.count == 9, "token expiry: couldn't tell, and no request")
        Stub.answer = (200, unauthorized)
        do { _ = try await client.projects(account: account, teams: [], discover: true); check(false, "a bad token throws") }
        catch { check((error as? AppError)?.isAuth == true, "a bad token through the client: an auth error") }
        Stub.answer = (429, "{}")
        do { _ = try await client.projects(account: account, teams: [], discover: true); check(false, "429 throws") }
        catch { check((error as? AppError)?.isRateLimit == true, "429: rate limited") }
        Stub.answer = (401, "{}")
        do { _ = try await client.projects(account: account, teams: [], discover: true); check(false, "401 throws") }
        catch { check((error as? AppError)?.isAuth == true, "an HTTP 401: an auth error") }
    }

    /// The real client against api.fly.io, once. Prints only counts and states.
    static func live(_ file: String) async throws {
        let token = try String(contentsOfFile: file, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines)
        let client = FlyClient(token: token)
        let account = Account(label: "live", provider: .fly)
        let result = try await client.projects(account: account, teams: [], discover: true)
        let label = try await client.suggestedLabel()
        let newest = result.projects.compactMap(\.latest.first)
        let states = Dictionary(grouping: newest, by: \.state.label).mapValues(\.count)
        print("LIVE apps=\(result.projects.count) orgs=\(Set(result.projects.map(\.teamID)).count) withReleases=\(newest.count) newestStates=\(states)")
        print("LIVE label non-empty=\(!label.isEmpty) not-default=\(label != "Fly.io") unreachable=\(result.unreachable.count) rateLimited=\(result.rateLimited)")
        print("LIVE siteURLs=\(newest.filter { $0.siteURL != nil }.count) versions=\(newest.allSatisfy { $0.commit?.hasPrefix("v") == true }) urls=\(newest.allSatisfy { $0.url?.host == "fly.io" })")
        let expiry = await client.tokenExpiry(teams: [])
        print("LIVE tokenExpiry couldn't-tell=\(expiry == nil)")
        guard newest.contains(where: { $0.state == .ready }) else { print("FAIL no ready release"); exit(1) }
        print("PASS live read")
    }
}
'''.replace('__POST__', post).replace('__NOTIFICATION__', notification)

with tempfile.TemporaryDirectory(prefix='deployedyet-fly-proof-') as tmp:
    path = Path(tmp)
    (path / 'proof.swift').write_text(models + '\n' + vercel + '\n' + fly + '\n' + fixture)
    subprocess.run(['swiftc', '-parse-as-library', str(path / 'proof.swift'), '-o', str(path / 'proof')], check=True)
    subprocess.run([str(path / 'proof')], check=True)
