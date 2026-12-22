#!/usr/bin/env python3
"""Stuck builds: compile the production rule and Store code with synthetic data and check every rule.

1. Models.swift with `BuildEstimate.stuck` (thresholds with and without an estimate, queued, waiting and finished
   never stuck, resume after approval honoured, wording), plus the Store methods that track waits, notify stuck builds
   and notify finishes, around an in-memory fixture store: one notification per deploy id across passes and across a
   simulated relaunch, only for projects fetched this pass, the toggle, watched deploys, the finish still notifying,
   and the composed title, body, id and click.
2. The real `refresh()` with an in-memory provider (like monitoring-proof.py): only projects a provider returned this
   pass count as fresh, never ones carried from the cache after an error or an unreachable team.

Never constructs the real Store, reads user defaults or Keychain, posts a notification or contacts a provider.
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

methods = '\n'.join(extract(name) for name in [
    'private func tracked(', 'func typicalBuildTime(', 'private func trackWaits(', 'private func checkStuck(',
    'private func postStuck(', 'private func notifyFinished(', 'private func post(',
]).replace('private ', '').replace('UNUserNotificationCenter.current().add(', 'fixtureAdd(')\
    .replace('UNUserNotificationCenter.current().removeDeliveredNotifications(', 'fixtureRemove(')
notification = extract('enum DeployNotification')
models = (root / 'Models.swift').read_text()
models = models.replace(extract('func client(token:', models), '')

fixture = r'''
import SwiftUI
import UserNotifications

var delivered: [UNNotificationRequest] = []
func fixtureAdd(_ request: UNNotificationRequest) { delivered.append(request) }
/// Stands in for UserDefaults: what a relaunch reads back.
var disk: [String: Date] = [:]
var removed: [String] = []
func fixtureRemove(withIdentifiers ids: [String]) { removed += ids }
let account = UUID()

final class FixtureStore {
    var projects: [Project] = []
    var selected: Set<String> = []
    var productionOnly: Set<String> = []
    var trackPreviews = true
    var buildSamples: [String: [BuildEstimate.Sample]] = [:]
    var waited: Set<String> = []
    var resumedAt: [String: Date] = [:]
    var seen: [String: DeployState] = [:]
    var seenProjects: Set<String> = []
    var lastNotifyPass: Date?
    var watched: Set<String> = []
    var justFinished = false
    var notifyFailed = true, notifyReady = true, notifyApproval = true, notifyStuck = true
    var stuckNotified: [String: Date] { didSet { disk = stuckNotified } }
    init() { stuckNotified = disk } // like Store.init loading "stuckNotified"
    METHODS
}

NOTIFICATION

@main struct Proof {
    static func main() throws {
        let now = Date()
        func check(_ ok: @autoclosure () -> Bool, _ message: String) { if !ok() { print("FAIL \(message)"); exit(1) }; print("PASS \(message)") }
        func d(_ id: String, _ state: DeployState, project: String = "api", minutesAgo: Double, startedAgo: Double? = nil, queued: Bool = false,
               provider: Provider = .vercel, production: Bool = true, message: String? = "Ship the thing\nmore") -> Deploy {
            Deploy(id: id, provider: provider, projectID: project, projectName: project, accountLabel: "fixture", team: "acme",
                   state: state, isProduction: production, branch: "main", message: message, createdAt: now.addingTimeInterval(-minutesAgo * 60),
                   startedAt: queued ? nil : now.addingTimeInterval(-(startedAgo ?? minutesAgo) * 60), duration: nil,
                   url: URL(string: "https://vercel.com/acme/\(project)/\(id)"), siteURL: URL(string: "https://\(project).example.com"), projectURL: nil)
        }
        func stuck(_ deploy: Deploy, typical: TimeInterval?, resumedAgo: Double? = nil) -> BuildEstimate.Stuck? {
            BuildEstimate.stuck(deploy, typical: typical, at: now, resumedAt: resumedAgo.map { now.addingTimeInterval(-$0 * 60) })
        }

        // MARK: the rule, with an estimate: 2x the median and at least 10 minutes over
        check(stuck(d("a", .building, minutesAgo: 30, startedAgo: 11.9), typical: 120) == nil, "2m median: 11m54s is not stuck (needs 12m: +10m beats 2x)")
        check(stuck(d("a", .building, minutesAgo: 30, startedAgo: 12), typical: 120) == .init(elapsed: 720, usual: 120, queued: false), "2m median: stuck at 12m")
        check(stuck(d("a", .building, minutesAgo: 60, startedAgo: 39.9), typical: 1200) == nil, "20m median: 39m54s is not stuck (needs 40m: 2x beats +10m)")
        check(stuck(d("a", .building, minutesAgo: 60, startedAgo: 40), typical: 1200)?.usual == 1200, "20m median: stuck at 40m")
        check(stuck(d("a", .building, minutesAgo: 45, startedAgo: 5), typical: 120) == nil,
              "with an estimate, queue time before the start doesn't count (45m since created, 5m building)")
        check(BuildEstimate.phase(d("a", .building, minutesAgo: 30, startedAgo: 5), typical: 120, at: now) == .overdue(usual: 120),
              "the row already reads overdue (\"usually 2m\") well before the alert")

        // without one, or before the build starts: 30 minutes since created
        check(stuck(d("a", .building, minutesAgo: 29.9, startedAgo: 29), typical: nil) == nil, "no estimate: 29m54s is not stuck")
        check(stuck(d("a", .building, minutesAgo: 30, startedAgo: 29), typical: nil) == .init(elapsed: 1800, usual: nil, queued: false), "no estimate: stuck at 30m since created")
        check(stuck(d("a", .building, minutesAgo: 20, queued: true), typical: 120) == nil, "queued (no start yet) with an estimate: 20m isn't stuck, the 12m rule needs a start")
        check(stuck(d("a", .building, minutesAgo: 32, queued: true), typical: 120) == .init(elapsed: 1920, usual: nil, queued: true), "queued 32m: stuck, as queued")

        // never anything but building
        for state in [DeployState.waiting, .ready, .failed, .canceled] {
            check(stuck(d("a", state, minutesAgo: 3 * 1440), typical: 120) == nil && stuck(d("a", state, minutesAgo: 3 * 1440), typical: nil) == nil,
                  "\(state.label) for 3 days is never stuck")
        }

        // a resume after approval moves the start, on both rules
        let approved = d("w", .building, minutesAgo: 3 * 1440) // GitHub keeps the 3-day-old start
        check(stuck(approved, typical: 120) != nil, "without the resume time an approved run would read stuck")
        check(stuck(approved, typical: 120, resumedAgo: 1) == nil, "resumed 1m ago, 2m median: not stuck")
        check(stuck(approved, typical: 120, resumedAgo: 13)?.elapsed == 780, "resumed 13m ago: stuck, counted from the resume")
        check(stuck(approved, typical: nil, resumedAgo: 5) == nil, "no estimate, resumed 5m ago: not stuck")
        check(stuck(d("x", .building, minutesAgo: 20, startedAgo: 13), typical: 120, resumedAgo: 3 * 1440) != nil, "an older resume time never moves a later start back")

        // wording
        check(BuildEstimate.Stuck(elapsed: 840, usual: 120, queued: false).text == "Building 14m, usually 2m.", "text: Building 14m, usually 2m.")
        check(BuildEstimate.Stuck(elapsed: 1800, usual: nil, queued: false).text == "Building 30m.", "text: Building 30m.")
        check(BuildEstimate.Stuck(elapsed: 1920, usual: nil, queued: true).text == "Queued for 32m.", "text: Queued for 32m.")
        check(BuildEstimate.Stuck(elapsed: 750, usual: 40, queued: false).text == "Building 13m, usually 40s.", "text: under a minute usual reads in seconds")
        check(BuildEstimate.Stuck(elapsed: 4800, usual: 1800, queued: false).text == "Building 1h 20m, usually 30m.", "text: past an hour reads 1h 20m")
        check(BuildEstimate.Stuck(elapsed: 7200, usual: nil, queued: true).text == "Queued for 2h.", "text: whole hours read 2h")

        // MARK: Store: one notification per stuck deploy
        let samples = (0..<3).map { BuildEstimate.Sample(id: "s\($0)", createdAt: now.addingTimeInterval(-Double($0) * 3600), duration: 120) }
        func project(_ id: String, _ deploys: [Deploy]) -> Project {
            Project(id: id, name: id, accountID: account, teamID: "acme", team: "acme", latest: deploys)
        }
        func pass(_ store: FixtureStore, _ deploys: [String: [Deploy]], fresh: Set<String>? = nil, at time: Date = now) {
            store.projects = deploys.keys.sorted().map { project($0, deploys[$0]!) }
            store.trackWaits(at: time)
            store.notifyFinished()
            store.checkStuck(fresh: Set((fresh ?? Set(deploys.keys)).map { "\(account):\($0)" }), at: time)
        }
        func fresh() -> FixtureStore {
            let s = FixtureStore()
            s.buildSamples = ["api": samples]
            s.selected = ["api", "web", "docs"]
            return s
        }
        var store = fresh()
        pass(store, ["api": [d("b1", .building, minutesAgo: 14, startedAgo: 13)]])
        check(delivered.count == 1, "13m into a 2m build: one notification")
        let n = delivered[0]
        check(n.content.title == "api is taking longer than usual", "title: \(n.content.title)")
        check(n.content.body == "Building 13m, usually 2m.\nShip the thing", "body: elapsed and usual, then the commit subject: \(n.content.body.debugDescription)")
        check(n.identifier == "stuck-b1" && n.content.threadIdentifier == "api" && n.content.categoryIdentifier.isEmpty && n.content.subtitle.isEmpty,
              "its own id (a finish doesn't replace it), stacked with the project, no buttons")
        check(DeployNotification.response(action: UNNotificationDefaultActionIdentifier, userInfo: n.content.userInfo) == .open(URL(string: "https://vercel.com/acme/api/b1")!),
              "clicking it opens the deploy, like other deploy notifications")
        check(store.stuckNotified == ["b1": now] && disk == ["b1": now], "remembered with when, and saved")
        for _ in 0..<3 { pass(store, ["api": [d("b1", .building, minutesAgo: 14, startedAgo: 13)]]) }
        check(delivered.count == 1, "still stuck on the next passes: no repeat")

        store = fresh() // relaunch: a new Store reading what was saved
        pass(store, ["api": [d("b1", .building, minutesAgo: 20, startedAgo: 19)]])
        check(delivered.count == 1, "relaunched while still stuck: no repeat")

        // Out of view for a pass (a Cloudflare builds/latest blip drops the build row, untrack and re-track): still remembered.
        pass(store, ["api": [d("wr", .ready, minutesAgo: 600)]])
        check(store.stuckNotified["b1"] != nil, "dropped out of one pass: still remembered")
        pass(store, ["api": [d("b1", .building, minutesAgo: 21, startedAgo: 20)]])
        check(delivered.count == 1, "back in view, still stuck: no second alert")

        check(removed.isEmpty, "nothing withdrawn while it's still building")
        pass(store, ["api": [d("b1", .failed, minutesAgo: 20, startedAgo: 19)]])
        check(delivered.count == 2 && delivered[1].identifier == "b1" && delivered[1].content.subtitle == "Build failed. Click to see why.",
              "the stuck build fails: its normal failure notification still posts")
        check(removed == ["stuck-b1"], "and its stale \"taking longer than usual\" banner is withdrawn")
        pass(store, ["api": [d("b1", .failed, minutesAgo: 20, startedAgo: 19)]])
        check(removed == ["stuck-b1"], "withdrawn once, not again on every later pass")
        pass(store, ["api": [d("k1", .building, minutesAgo: 40)]])
        pass(store, ["api": [d("k1", .canceled, minutesAgo: 40)]])
        check(removed == ["stuck-b1", "stuck-k1"], "a stuck build that's canceled: its banner is withdrawn too")
        pass(store, ["api": [d("v1", .building, minutesAgo: 40)]])
        pass(store, ["api": [d("v1", .waiting, minutesAgo: 40)]])
        check(removed == ["stuck-b1", "stuck-k1"], "stuck, then waiting for a second approval: banner kept")
        pass(store, ["api": [d("v1", .failed, minutesAgo: 40)]])
        check(removed == ["stuck-b1", "stuck-k1", "stuck-v1"], "then rejected (failed): withdrawn")
        pass(store, ["api": [d("b2", .ready, minutesAgo: 1)]], at: now.addingTimeInterval(6 * 86_400))
        check(store.stuckNotified["b1"] != nil, "6 days later: still remembered")
        pass(store, ["api": [d("b2", .ready, minutesAgo: 1)]], at: now.addingTimeInterval(7 * 86_400))
        check(store.stuckNotified.isEmpty && disk.isEmpty, "7 days later: forgotten, on disk too")

        // Fetched this pass or not: a cached "building" row says nothing about now.
        delivered = []
        disk = [:] // a new scenario, not a relaunch
        store = fresh()
        pass(store, ["api": [d("c1", .building, minutesAgo: 3 * 1440)], "web": [d("c2", .building, minutesAgo: 2 * 1440)]], fresh: [])
        check(delivered.isEmpty && store.stuckNotified.isEmpty, "launch with ancient cached builds and nothing fetched (offline): nothing, not remembered")
        pass(store, ["api": [d("c1", .ready, minutesAgo: 3 * 1440)], "web": [d("c2", .building, minutesAgo: 2 * 1440)]], fresh: ["api"])
        check(delivered.map(\.identifier) == ["c1"], "the fetched project finished (its normal live notification); the other account still can't be read: no stuck alert")
        delivered = []
        pass(store, ["api": [d("c1", .ready, minutesAgo: 3 * 1440)], "web": [d("c2", .building, minutesAgo: 2 * 1440)]], fresh: ["api", "web"])
        check(delivered.count == 1 && delivered[0].identifier == "stuck-c2", "still building in a fresh fetch: one alert (a genuinely stuck build at launch)")
        check(delivered[0].content.body == "Building 48h.\nShip the thing", "no estimate for web, 2 days in: no usual time, in hours: \(delivered[0].content.body.debugDescription)")
        delivered = []
        disk = [:]
        store = fresh()
        store.projects = [project("api", [d("x1", .building, minutesAgo: 40)])]
        store.checkStuck(fresh: ["\(UUID()):api"], at: now)
        check(delivered.isEmpty, "another account fetched the same project id: this account's copy isn't fresh")

        // queued wording, a preview, and the place when there's no commit subject
        delivered = []
        disk = [:] // a new scenario, not a relaunch
        store = fresh()
        pass(store, ["docs": [d("q1", .building, project: "docs", minutesAgo: 32, queued: true, production: false, message: nil)]])
        check(delivered.count == 1 && delivered[0].content.body == "Queued for 32m.\nmain · preview", "queued preview, no subject: \(delivered.first?.content.body.debugDescription ?? "nil")")
        pass(store, ["docs": [d("q2", .building, project: "docs", minutesAgo: 31, queued: true, provider: .github, message: nil)]])
        check(delivered.count == 2 && delivered[1].content.body == "Queued for 31m.\nmain", "GitHub names only the branch, like other notifications")

        // multiple stuck at once: one each
        delivered = []
        disk = [:] // a new scenario, not a relaunch
        store = fresh()
        pass(store, ["api": [d("m1", .building, minutesAgo: 15, startedAgo: 15), d("m0", .building, minutesAgo: 40, startedAgo: 39)],
                     "web": [d("m2", .building, project: "web", minutesAgo: 35)]])
        check(Set(delivered.map(\.identifier)) == ["stuck-m1", "stuck-m0", "stuck-m2"] && delivered.count == 3, "three stuck deploys: three notifications")

        // not tracked: unpicked, or a preview of a production-only project
        delivered = []
        disk = [:] // a new scenario, not a relaunch
        store = fresh()
        store.selected = ["web"]
        store.productionOnly = ["web"]
        pass(store, ["api": [d("u1", .building, minutesAgo: 40)], "web": [d("u2", .building, project: "web", minutesAgo: 40, production: false)]])
        check(delivered.isEmpty, "an unpicked project or an untracked preview: nothing")

        // waiting, then approved: counts from the resume
        delivered = []
        disk = [:] // a new scenario, not a relaunch
        store = fresh()
        pass(store, ["api": [d("w1", .waiting, minutesAgo: 3 * 1440)]], at: now.addingTimeInterval(-60))
        pass(store, ["api": [d("w1", .building, minutesAgo: 3 * 1440)]])
        check(delivered.isEmpty && store.resumedAt["w1"] == now, "waiting for 3 days, then approved: not stuck")
        pass(store, ["api": [d("w1", .building, minutesAgo: 3 * 1440)]], at: now.addingTimeInterval(13 * 60))
        check(delivered.count == 1 && delivered[0].content.body.hasPrefix("Building 13m, usually 2m."), "13m after the approval: stuck, counted from the resume")

        // the toggle, and watched deploys
        delivered = []
        disk = [:] // a new scenario, not a relaunch
        store = fresh()
        store.notifyStuck = false
        store.watched = ["t1"]
        pass(store, ["api": [d("t1", .building, minutesAgo: 20)]])
        check(delivered.isEmpty && store.stuckNotified.isEmpty, "toggle off: no notification, even for a watched build")
        store.notifyStuck = true
        pass(store, ["api": [d("t1", .building, minutesAgo: 20)]])
        check(delivered.count == 1 && store.watched == ["t1"], "toggle on: a watched build gets the stuck alert, and stays watched")
        store.notifyReady = false
        pass(store, ["api": [d("t1", .ready, minutesAgo: 20)]])
        check(delivered.count == 2 && delivered[1].identifier == "t1" && delivered[1].content.subtitle == "Yep, it's live." && store.watched.isEmpty,
              "the watched stuck build lands: its finish still notifies")
    }
}
'''.replace('METHODS', methods).replace('NOTIFICATION', notification)

# The real refresh(): which projects count as fetched this pass (synthetic types, like monitoring-proof).
refresh_fixture = r'''
import Foundation
struct TeamRef: Hashable { let id: String; let name: String }
enum DeployState { case failed, ready, building }
struct Deploy { let id: String; let state: DeployState }
struct Project { let id: String; let accountID: UUID; let teamID: String; let latest: [Deploy] }
struct Result { var projects: [Project]; var unreachable: [TeamRef]; var rateLimited: Bool }
struct Provider { func client(token: String) -> Client { Client() } }
struct Account { let id: UUID; let provider = Provider(); var tokenExpires: Date? }
enum AppError: Error { case network; var isAuth: Bool { false }; var isRateLimit: Bool { false }; func message(tokenExpires: Date?) -> String { "network" } }
struct Client { func projects(account: Account, teams: Set<String>, discover: Bool) async throws -> Result {
    if fixtureThrows.contains(account.id) { throw AppError.network }; return fixtureResult[account.id]! } }
enum Keychain { static func get(_ id: UUID) -> String? { "synthetic" } }
struct Ack: Hashable { let accountID: UUID; let projectID: String; let deploymentID: String }
var fixtureThrows: Set<UUID> = []
var fixtureResult: [UUID: Result] = [:]
var freshSeen: [Set<String>] = []
@MainActor final class FixtureStore {
    var refreshing = false; var lastFull: Date?; var lastPicked: Date?; var lastAttempt: Date?
    var accounts: [Account] = []; var projects: [Project] = []; var selected: Set<String> = []
    var credentialVersions: [UUID: Int] = [:]; var backoff: [UUID: Date] = [:]
    var errors: [UUID: String] = [:]; var accountErrors: [UUID: String] = [:]
    var fullUnreachable: [UUID: [TeamRef]] = [:]; var lastSuccessfulChecks: [UUID: Date] = [:]
    var acknowledgedFailures: Set<Ack> = []; var known: Set<String>?
    func tracked(_ project: Project) -> [Deploy] { project.latest }
    func autoPick(_ projects: [Project], account: Account, client: Client, version: Int) async -> (projects: [Project], unreachable: [TeamRef], rateLimited: Bool) { (projects, [], false) }
    static func unreachableMessage(_ teams: [TeamRef]) -> String? { teams.isEmpty ? nil : "Unreachable" }
    static func writeCache(_ projects: [Project], successfulChecks: [UUID: Date]) {}
    func checkTokens() async {}
    func notifyFinished() {}; func updateWobble() {}; func learnBuildTimes() {}; func trackWaits() {}
    func checkStuck(fresh: Set<String>) { freshSeen.append(fresh) }
    REFRESH
}
@main struct Proof {
 @MainActor static func main() async {
    func check(_ ok: @autoclosure () -> Bool, _ message: String) { if !ok() { print("FAIL \(message)"); exit(1) }; print("PASS \(message)") }
    let store = FixtureStore(), id = UUID()
    store.accounts = [Account(id: id)]
    let cachedA = Project(id: "a", accountID: id, teamID: "t1", latest: [Deploy(id: "old", state: .building)])
    let cachedB = Project(id: "b", accountID: id, teamID: "t2", latest: [Deploy(id: "old2", state: .building)])
    store.projects = [cachedA, cachedB]; store.selected = ["a", "b"] // last-known rows from the disk cache
    fixtureThrows = [id]
    await store.refresh(full: true)
    check(freshSeen.last == [] && store.projects.count == 2, "the account can't be read: cached rows kept, none count as fetched")
    fixtureThrows = []
    fixtureResult[id] = Result(projects: [Project(id: "a", accountID: id, teamID: "t1", latest: [Deploy(id: "old", state: .building)])],
                               unreachable: [TeamRef(id: "t2", name: "Team 2")], rateLimited: false)
    await store.refresh(full: true)
    check(freshSeen.last == ["\(id):a"] && store.projects.map(\.id).sorted() == ["a", "b"], "one team unreachable: only the project fetched this pass counts")
    fixtureResult[id] = Result(projects: [cachedA, cachedB], unreachable: [], rateLimited: false)
    await store.refresh(full: true)
    check(freshSeen.last == ["\(id):a", "\(id):b"], "both fetched: both count")
    // Cloudflare's builds/latest blip: the Workers come back (without their build) and the team is reported unreachable.
    fixtureResult[id] = Result(projects: [cachedA, Project(id: "b", accountID: id, teamID: "t2", latest: [Deploy(id: "wrangler", state: .ready)])],
                               unreachable: [TeamRef(id: "t2", name: "Team 2")], rateLimited: false)
    await store.refresh(full: true)
    check(freshSeen.last == ["\(id):a"], "a team that errored doesn't count as fetched, even when it returned rows")
    // Two tokens see project p. The first errors; its stale cached copy wins the dedupe over the second's fresh one.
    let first = UUID(), second = UUID()
    store.accounts = [Account(id: first), Account(id: second)]
    store.projects = [Project(id: "p", accountID: first, teamID: "t3", latest: [Deploy(id: "stale", state: .building)])]
    store.selected = ["p"]
    fixtureThrows = [first]
    fixtureResult[second] = Result(projects: [Project(id: "p", accountID: second, teamID: "t3", latest: [Deploy(id: "stale", state: .ready)])],
                                   unreachable: [], rateLimited: false)
    await store.refresh(full: true)
    let kept = store.projects.first { $0.id == "p" }!
    check(kept.accountID == first && freshSeen.last == ["\(second):p"] && !freshSeen.last!.contains("\(kept.accountID):\(kept.id)"),
          "the kept copy is the failing account's cached one, and it doesn't count as fetched")
 }
}
'''.replace('REFRESH', extract('func refresh(full: Bool = false) async'))

with tempfile.TemporaryDirectory(prefix='deployedyet-stuck-proof-') as tmp:
    path = Path(tmp)
    (path / 'proof.swift').write_text(models + '\n' + fixture)
    subprocess.run(['swiftc', '-parse-as-library', str(path / 'proof.swift'), '-o', str(path / 'proof')], check=True)
    subprocess.run([str(path / 'proof')], check=True)
    (path / 'refresh.swift').write_text(refresh_fixture)
    subprocess.run(['swiftc', '-parse-as-library', str(path / 'refresh.swift'), '-o', str(path / 'refresh')], check=True)
    subprocess.run([str(path / 'refresh')], check=True)
