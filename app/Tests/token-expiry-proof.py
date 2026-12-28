#!/usr/bin/env python3
"""Token expiry warnings: compile the production code with synthetic data only (never a real token) and check every rule.

Models.swift and the four real provider clients, with every request answered by an in-process URLProtocol (no
network), plus Store's checkTokens / notifyExpiring / postTokenExpiry on a stub Store with notifications captured,
never delivered. Covers: GitHub's expiry header (both forms, missing, garbage) as read by the real getJSON, Vercel's
expiresAt as a number or a string, Cloudflare's verify (expires_on present, absent, expired; the account endpoint
fallback for account-owned tokens), the 7-day window, the wording, the 12-hour limit on Vercel and Cloudflare calls,
replacing a token, notifying once per token across a simulated relaunch, and the expired-token error message.

DEPLOYEDYET_SOURCES points at another Sources folder (e.g. a deliberately broken copy) to show the checks fail there.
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

store_methods = '\n'.join(extract(s) for s in [
    'func checkTokens(', 'private func notifyExpiring(', 'private func postTokenExpiry(',
]).replace('UNUserNotificationCenter.current().add(', 'fixtureAdd(')
# The refresh path must hand the stored expiry to the error message, or the wording check below proves nothing.
assert 'message(tokenExpires: account.tokenExpires)' in extract('func refresh(full: Bool = false) async'), \
    'refresh() no longer names the expiry when a token is rejected'

store = r'''
import Foundation
import UserNotifications

var delivered: [UNNotificationRequest] = []
func fixtureAdd(_ request: UNNotificationRequest) { delivered.append(request) }
enum Keychain { static func get(_ id: UUID) -> String? { "synthetic-\(id.uuidString.prefix(8))" } }

@MainActor final class FixtureStore {
    var accounts: [Account] = []
    var projects: [Project] = []
    var backoff: [UUID: Date] = [:]
    var credentialVersions: [UUID: Int] = [:]
    var notifyTokenExpiry = true
    METHODS
}
'''.replace('METHODS', store_methods)

fake = r'''
import Foundation

/// Answers every request in-process. Keyed by path; records what was asked and with which token.
final class FakeAPI: URLProtocol {
    struct Answer { var status = 200; var headers: [String: String] = [:]; var body = "{}" }
    nonisolated(unsafe) static var answers: [String: Answer] = [:]
    nonisolated(unsafe) static var asked: [String] = []
    static let lock = NSLock()

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        let path = request.url!.path
        let answer = Self.lock.withLock {
            Self.asked.append(path)
            return Self.answers[path] ?? Answer(status: 404)
        }
        let response = HTTPURLResponse(url: request.url!, statusCode: answer.status, httpVersion: "HTTP/1.1", headerFields: answer.headers)!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(answer.body.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}

    static func reset(_ new: [String: Answer]) { lock.withLock { answers = new; asked = [] } }
    static var calls: [String] { lock.withLock { asked } }
}
'''

main = r'''
import Foundation
import UserNotifications

@main struct Proof {
    @MainActor static func main() async throws {
        URLProtocol.registerClass(FakeAPI.self)
        func check(_ ok: Bool, _ message: String) { if !ok { print("FAIL \(message)"); exit(1) }; print("PASS \(message)") }
        let now = Date()
        let day: TimeInterval = 86_400
        let utc = { (s: String) in try! Date(s, strategy: .iso8601) }

        // MARK: GitHub's header
        check(TokenExpiry.github("2026-12-24 19:07:53 UTC") == utc("2026-12-24T19:07:53Z"), "GitHub header, UTC form")
        check(TokenExpiry.github("2026-12-24 19:07:53 -0800") == utc("2026-12-25T03:07:53Z"), "GitHub header, offset form")
        check(TokenExpiry.github("2026-12-24 19:07:53 +0000") == utc("2026-12-24T19:07:53Z"), "GitHub header, +0000 form")
        check(TokenExpiry.github("soon") == nil && TokenExpiry.github("") == nil && TokenExpiry.github("2026-12-24") == nil,
              "GitHub header, garbage is no date")

        // Through the real getJSON, from responses the app already makes (GET /user here). No extra call.
        let gh = GitHubClient(token: "synthetic-gh")
        FakeAPI.reset(["/user": .init(headers: ["github-authentication-token-expiration": "2026-12-24 19:07:53 UTC"], body: #"{"login":"octo"}"#)])
        _ = try await gh.suggestedLabel()
        check(await gh.tokenExpiry(teams: []) == .some(utc("2026-12-24T19:07:53Z")) && FakeAPI.calls == ["/user"],
              "GitHub: the header on an ordinary call is the expiry; tokenExpiry makes no call of its own")
        FakeAPI.reset(["/user": .init(headers: ["github-authentication-token-expiration": "whenever"], body: #"{"login":"octo"}"#)])
        _ = try await gh.suggestedLabel()
        check(await gh.tokenExpiry(teams: []) == .some(utc("2026-12-24T19:07:53Z")), "GitHub: a garbage header keeps what was known")
        FakeAPI.reset(["/user": .init(body: #"{"login":"octo"}"#)])
        _ = try await gh.suggestedLabel()
        check(await gh.tokenExpiry(teams: []) == .some(nil), "GitHub: no header means no expiry")
        check(await GitHubClient(token: "synthetic-never-called").tokenExpiry(teams: []) == nil, "GitHub: no call yet means unknown")
        FakeAPI.reset(["/user": .init(status: 401, headers: ["github-authentication-token-expiration": "2026-01-01 00:00:00 UTC"])])
        _ = try? await GitHubClient(token: "synthetic-rejected").suggestedLabel()
        check(await GitHubClient(token: "synthetic-rejected").tokenExpiry(teams: []) == nil, "GitHub: a rejected call notes nothing")

        // MARK: Vercel: expiresAt in ms, as a number or a numeric string
        let vercel = VercelClient(token: "synthetic-v")
        FakeAPI.reset(["/v5/user/tokens/current": .init(body: #"{"token":{"id":"t","name":"menu bar","expiresAt":1798142400000}}"#)])
        check(await vercel.tokenExpiry(teams: []) == .some(Date(timeIntervalSince1970: 1_798_142_400)), "Vercel: expiresAt as a number")
        FakeAPI.reset(["/v5/user/tokens/current": .init(body: #"{"token":{"id":"t","name":"menu bar","expiresAt":"1798142400000"}}"#)])
        check(await vercel.tokenExpiry(teams: []) == .some(Date(timeIntervalSince1970: 1_798_142_400)), "Vercel: expiresAt as a string")
        FakeAPI.reset(["/v5/user/tokens/current": .init(body: #"{"token":{"id":"t","name":"menu bar"}}"#)])
        check(await vercel.tokenExpiry(teams: []) == .some(nil), "Vercel: no expiresAt means no expiry")
        FakeAPI.reset(["/v5/user/tokens/current": .init(status: 403)])
        check(await vercel.tokenExpiry(teams: []) == nil, "Vercel: a failed read is unknown, not an error")
        FakeAPI.reset(["/v5/user/tokens/current": .init(body: #"{"token":{"expiresAt":"soon"}}"#)])
        check(await vercel.tokenExpiry(teams: []) == nil, "Vercel: a non-numeric expiresAt is unknown")

        // MARK: Cloudflare verify
        let cf = CloudflareClient(token: "synthetic-cf")
        FakeAPI.reset(["/client/v4/user/tokens/verify": .init(body: #"{"success":true,"result":{"id":"x","status":"active","expires_on":"2027-01-01T00:00:00Z"}}"#)])
        check(await cf.tokenExpiry(teams: ["acct1"]) == .some(utc("2027-01-01T00:00:00Z")) && FakeAPI.calls == ["/client/v4/user/tokens/verify"],
              "Cloudflare: expires_on from user verify, one call")
        FakeAPI.reset(["/client/v4/user/tokens/verify": .init(body: #"{"success":true,"result":{"id":"x","status":"active"}}"#)])
        check(await cf.tokenExpiry(teams: []) == .some(nil), "Cloudflare: no expires_on means no expiry")
        FakeAPI.reset(["/client/v4/user/tokens/verify": .init(body: #"{"success":true,"result":{"id":"x","status":"expired","expires_on":"2026-12-12T00:00:00Z"}}"#)])
        check(await cf.tokenExpiry(teams: []) == .some(utc("2026-12-12T00:00:00Z")), "Cloudflare: expired, with its date")
        FakeAPI.reset(["/client/v4/user/tokens/verify": .init(body: #"{"success":true,"result":{"id":"x","status":"expired"}}"#)])
        check(await cf.tokenExpiry(teams: []) == nil, "Cloudflare: expired without a date is unknown, never 'no expiry'")
        // Account-owned (cfat_) tokens: user verify refuses, the first account's verify answers.
        FakeAPI.reset(["/client/v4/user/tokens/verify": .init(status: 401),
                       "/client/v4/accounts/acct1/tokens/verify": .init(body: #"{"success":true,"result":{"id":"x","status":"active","expires_on":"2027-02-01T00:00:00Z"}}"#)])
        check(await cf.tokenExpiry(teams: ["acct1", "acct2"]) == .some(utc("2027-02-01T00:00:00Z"))
              && FakeAPI.calls == ["/client/v4/user/tokens/verify", "/client/v4/accounts/acct1/tokens/verify"],
              "Cloudflare: account token falls back to one account's verify")
        FakeAPI.reset(["/client/v4/user/tokens/verify": .init(status: 401)])
        check(await cf.tokenExpiry(teams: ["acct1"]) == nil && FakeAPI.calls.count == 2, "Cloudflare: both refuse, unknown")
        FakeAPI.reset([:])
        check(await cf.tokenExpiry(teams: []) == nil && FakeAPI.calls.count == 1, "Cloudflare: no accounts known, user verify only")

        // MARK: the 7-day window and the wording
        check(TokenExpiry.isSoon(now.addingTimeInterval(6.9 * day), now: now), "6.9 days out warns")
        check(!TokenExpiry.isSoon(now.addingTimeInterval(7.1 * day), now: now), "7.1 days out doesn't")
        check(!TokenExpiry.isSoon(now.addingTimeInterval(-60), now: now) && !TokenExpiry.isSoon(nil, now: now),
              "expired or unknown doesn't warn (expired goes through the error path)")
        let noon = Calendar.current.date(bySettingHour: 12, minute: 0, second: 0, of: utc("2026-12-19T12:00:00Z"))!
        check(TokenExpiry.relative(noon.addingTimeInterval(3 * day), now: noon) == "in 3 days"
              && TokenExpiry.relative(noon.addingTimeInterval(day), now: noon) == "tomorrow"
              && TokenExpiry.relative(noon.addingTimeInterval(3600), now: noon) == "today", "relative days by calendar")
        let soon = TokenExpiry.settingsLine(noon.addingTimeInterval(3 * day), now: noon)
        check(soon?.text == "Token expires in 3 days" && soon?.warn == true, "Settings, within 7 days: \(soon?.text ?? "nil"), warning style")
        let far = TokenExpiry.settingsLine(noon.addingTimeInterval(30 * day), now: noon)
        check(far?.text == "Token expires Jan 18, 2027" && far?.warn == false, "Settings, far off: \(far?.text ?? "nil"), secondary style")
        let gone = TokenExpiry.settingsLine(noon.addingTimeInterval(-7 * day), now: noon)
        check(gone?.text == "Token expired Dec 12" && gone?.warn == true, "Settings, expired: \(gone?.text ?? "nil"), warning style")
        check(TokenExpiry.settingsLine(nil, now: noon) == nil, "Settings: nothing when the expiry isn't known")
        var acme = Account(label: "acme", provider: .github)
        acme.tokenExpires = noon.addingTimeInterval(3 * day)
        check(TokenExpiry.menuLine(acme, now: noon) == "GitHub token for acme expires in 3 days", "menu: \(TokenExpiry.menuLine(acme, now: noon) ?? "nil")")
        acme.tokenExpires = noon.addingTimeInterval(8 * day)
        check(TokenExpiry.menuLine(acme, now: noon) == nil, "menu: nothing 8 days out")

        // MARK: the expired-token error
        let past = noon.addingTimeInterval(-7 * day)
        check(AppError.http(401, .github).message(tokenExpires: past, now: noon) == "GitHub token expired on Dec 12. Replace it in Settings.", "401 names the expiry")
        check(AppError.http(403, .cloudflare).message(tokenExpires: past, now: noon) == "Cloudflare token expired on Dec 12. Replace it in Settings.", "403 names it too")
        check(AppError.http(401, .vercel).message(tokenExpires: noon.addingTimeInterval(day), now: noon) == AppError.http(401, .vercel).errorDescription
              && AppError.http(401, .vercel).message(tokenExpires: nil, now: noon) == AppError.http(401, .vercel).errorDescription,
              "not expired, or unknown: the usual rejected message")
        // getJSON turns GitHub's exhausted-rate-limit 403 into 429; that must never read as an expired token.
        FakeAPI.reset(["/user": .init(status: 403, headers: ["x-ratelimit-remaining": "0"])])
        do { _ = try await GitHubClient(token: "synthetic-limited").suggestedLabel(); check(false, "rate limit should throw") }
        catch let error as AppError {
            check(error.isRateLimit && error.message(tokenExpires: past, now: noon) == "GitHub Actions is rate limiting. Trying again in a minute.",
                  "GitHub's rate-limit 403 stays a rate limit, even past the expiry")
        }

        // MARK: Store: reads, the 12-hour limit, notifications once per token
        let store = FixtureStore()
        let v = Account(label: "Acme Vercel", provider: .vercel)
        let c = Account(label: "Acme CF", provider: .cloudflare)
        let g = Account(label: "octo", provider: .github)
        store.accounts = [v, c, g]
        store.projects = [Project(id: "cf-pages:x", name: "x", accountID: c.id, teamID: "acct1", team: "Acme", latest: [])]
        let soonMs = Int((now.addingTimeInterval(3 * day).timeIntervalSince1970 * 1000).rounded())
        let all: [String: FakeAPI.Answer] = [
            "/v5/user/tokens/current": .init(body: #"{"token":{"expiresAt":\#(soonMs)}}"#),
            "/client/v4/user/tokens/verify": .init(status: 401),
            "/client/v4/accounts/acct1/tokens/verify": .init(body: #"{"success":true,"result":{"status":"active","expires_on":"2030-01-01T00:00:00Z"}}"#),
            "/user": .init(headers: ["github-authentication-token-expiration": "2030-06-01 00:00:00 UTC"], body: #"{"login":"octo"}"#),
        ]
        FakeAPI.reset(all)
        _ = try await GitHubClient(token: Keychain.get(g.id)!).suggestedLabel() // the refresh's own call
        FakeAPI.reset(all)
        await store.checkTokens(now: now)
        check(FakeAPI.calls.sorted() == ["/client/v4/accounts/acct1/tokens/verify", "/client/v4/user/tokens/verify", "/v5/user/tokens/current"],
              "first check: Vercel once, Cloudflare user then account verify, GitHub nothing (\(FakeAPI.calls))")
        check(store.accounts[0].tokenExpires.map { abs($0.timeIntervalSince(now.addingTimeInterval(3 * day))) < 1 } == true
              && store.accounts[1].tokenExpires == utc("2030-01-01T00:00:00Z") && store.accounts[2].tokenExpires == utc("2030-06-01T00:00:00Z"),
              "each account stores its expiry")
        check(delivered.count == 1 && delivered[0].content.title == "Acme Vercel token expires in 3 days"
              && delivered[0].content.body == "Replace it in Settings." && delivered[0].content.userInfo["accountID"] as? String == v.id.uuidString,
              "one notification, for the token within 7 days, carrying its account")
        check(DeployNotification.response(action: UNNotificationDefaultActionIdentifier, userInfo: delivered[0].content.userInfo)
              == .openAccount(v.id), "clicking it opens Settings on that account")

        FakeAPI.reset(all)
        await store.checkTokens(now: now.addingTimeInterval(11 * 3600))
        check(FakeAPI.calls.isEmpty && delivered.count == 1, "11 hours later: no Vercel or Cloudflare call, no repeat notification")
        FakeAPI.reset(all)
        await store.checkTokens(now: now.addingTimeInterval(12.5 * 3600))
        check(FakeAPI.calls.filter { $0.hasSuffix("tokens/current") }.count == 1 && FakeAPI.calls.filter { $0.hasSuffix("/verify") }.count == 2,
              "12.5 hours later: asked again, once each")
        // A failed read keeps what was known, and still counts against the limit.
        FakeAPI.reset([:])
        let before = store.accounts.map(\.tokenExpires)
        await store.checkTokens(now: now.addingTimeInterval(25 * 3600))
        check(store.accounts.map(\.tokenExpires) == before, "failed reads keep the stored expiries")
        FakeAPI.reset(all)
        await store.checkTokens(now: now.addingTimeInterval(26 * 3600))
        check(FakeAPI.calls.isEmpty, "and a failed read isn't retried within 12 hours either")
        // Rate limited: left alone.
        store.backoff[v.id] = now.addingTimeInterval(40 * 3600)
        FakeAPI.reset(all)
        await store.checkTokens(now: now.addingTimeInterval(38 * 3600))
        check(!FakeAPI.calls.contains("/v5/user/tokens/current"), "an account in rate-limit cooldown isn't asked")
        store.backoff = [:]
        // Two passes at once (a full refresh and a new account): each token is still asked once.
        FakeAPI.reset(all)
        async let first: Void = store.checkTokens(now: now.addingTimeInterval(51 * 3600))
        async let second: Void = store.checkTokens(now: now.addingTimeInterval(51 * 3600))
        _ = await (first, second)
        check(FakeAPI.calls.filter { $0.hasSuffix("tokens/current") }.count == 1 && FakeAPI.calls.filter { $0.hasSuffix("/verify") }.count == 2,
              "overlapping passes ask each token once (\(FakeAPI.calls))")

        // Relaunch: accounts come back from their saved JSON; the notification isn't repeated.
        let saved = try JSONEncoder().encode(store.accounts)
        let relaunched = FixtureStore()
        relaunched.accounts = try JSONDecoder().decode([Account].self, from: saved)
        relaunched.projects = store.projects
        check(relaunched.accounts == store.accounts, "expiry, last check and notified date survive a relaunch")
        FakeAPI.reset(all)
        await relaunched.checkTokens(now: now.addingTimeInterval(2 * 3600))
        check(delivered.count == 1 && FakeAPI.calls.isEmpty, "after a relaunch: no repeat notification, no early call")
        // Older saved accounts (no expiry fields) still decode.
        let old = try JSONDecoder().decode([Account].self, from: Data(#"[{"id":"\#(UUID().uuidString)","label":"old","provider":"vercel"}]"#.utf8))
        check(old[0].tokenExpires == nil && old[0].tokenChecked == nil, "accounts saved by older versions still load")

        // A new token (replaceToken clears the date and last check) with a new expiry notifies again.
        let i = relaunched.accounts.firstIndex { $0.id == v.id }!
        relaunched.accounts[i].tokenExpires = nil
        relaunched.accounts[i].tokenChecked = nil
        let newMs = soonMs + 2 * 86_400_000
        FakeAPI.reset(["/v5/user/tokens/current": .init(body: #"{"token":{"expiresAt":"\#(newMs)"}}"#)])
        await relaunched.checkTokens(now: now.addingTimeInterval(3 * 3600))
        check(FakeAPI.calls == ["/v5/user/tokens/current"] && delivered.count == 2 && delivered[1].content.title.hasPrefix("Acme Vercel token expires"),
              "a replaced token is read right away and its own expiry notifies once")
        await relaunched.checkTokens(now: now.addingTimeInterval(4 * 3600))
        check(delivered.count == 2, "and only once")

        // The toggle off: nothing posted, nothing marked, so turning it on later still tells you.
        let quiet = FixtureStore()
        var q = Account(label: "Quiet", provider: .github)
        q.tokenExpires = now.addingTimeInterval(2 * day)
        quiet.accounts = [q]
        quiet.notifyTokenExpiry = false
        await quiet.checkTokens(now: now)
        check(delivered.count == 2 && quiet.accounts[0].expiryNotified == nil, "toggle off: no notification")
        quiet.notifyTokenExpiry = true
        await quiet.checkTokens(now: now)
        check(delivered.count == 3 && delivered[2].content.title == "Quiet token expires in 2 days", "toggle on: it notifies")
        // Past the expiry: no notification (the error path says so).
        var e = Account(label: "Expired", provider: .github)
        e.tokenExpires = now.addingTimeInterval(-day)
        quiet.accounts = [e]
        await quiet.checkTokens(now: now)
        check(delivered.count == 3, "an already-expired token doesn't notify")
    }
}
'''

notification = extract('enum DeployNotification')

with tempfile.TemporaryDirectory(prefix='deployedyet-token-expiry-proof-') as tmp:
    path = Path(tmp)
    files = {'Proof.swift': main, 'Store.swift': store, 'Fake.swift': fake,
             'Notification.swift': 'import Foundation\nimport UserNotifications\n' + notification}
    for name in ['Models.swift', 'VercelClient.swift', 'CloudflareClient.swift', 'GitHubClient.swift', 'FlyClient.swift']:
        files[name] = (root / name).read_text()
    for name, text in files.items():
        (path / name).write_text(text)
    subprocess.run(['swiftc', '-parse-as-library', *files, '-o', 'proof'], cwd=tmp, check=True)
    subprocess.run([str(path / 'proof')], check=True)
