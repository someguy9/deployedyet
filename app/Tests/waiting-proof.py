#!/usr/bin/env python3
"""Deploys held for approval (GitHub run status `waiting`): compile the production code with synthetic data and check
every rule.

1. Models.swift + GitHubClient.swift in one file (their wire types are private), with the Store methods that rank,
   headline, estimate, learn and notify, around an in-memory fixture store. Covers: run -> state mapping and group
   precedence, pending_deployments detail text, DeployState/Deploy cache compatibility, severity order, rows, headline,
   resumed-build estimates, sample skipping, and the notification decisions (posts are captured, never delivered).
2. The real `refresh()` with an in-memory provider (like monitoring-proof.py): a quick 5s pass skips waiting-only
   projects.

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
    'var rows: [Deploy]', 'func needsFailureAttention(', 'private func tracked(', 'var anyBuilding: Bool', 'var showsIcon: Bool',
    'var overall: DeployState?', 'func headline(at now: Date)', 'func typicalBuildTime(', 'func buildPhase(',
    'private func trackWaits(', 'private func learnBuildTimes(', 'private func notifyFinished(', 'private func forgetSeen(',
    'private func post(',
]).replace('private ', '').replace('UNUserNotificationCenter.current().add(', 'fixtureAdd(')
notification = extract('enum DeployNotification')
models = (root / 'Models.swift').read_text()
models = models.replace(extract('func client(token:', models), '')
github = (root / 'GitHubClient.swift').read_text()

fixture = r'''
import SwiftUI
import UserNotifications

var delivered: [UNNotificationRequest] = []
func fixtureAdd(_ request: UNNotificationRequest) { delivered.append(request) }

final class FixtureStore {
    var projects: [Project] = []
    var selected: Set<String> = []
    var productionOnly: Set<String> = []
    var trackPreviews = true
    var monitoringDegraded = false
    var iconOnlyWhenBusy = true, accounts = [Account(label: "fixture", provider: .github)], menuOpen = false, justLanded = false
    var buildSamples: [String: [BuildEstimate.Sample]] = [:]
    var waited: Set<String> = []
    var resumedAt: [String: Date] = [:]
    var seen: [String: DeployState] = [:]
    var seenProjects: Set<String> = []
    var lastNotifyPass: Date?
    var watched: Set<String> = []
    var stuckNotified: [String: Date] = [:]
    var justFinished = false
    var notifyFailed = true, notifyReady = true, notifyApproval = true
    func isAcknowledged(_ deploy: Deploy) -> Bool { false }
    METHODS
}

NOTIFICATION

@main struct Proof {
    static func main() throws {
        let now = Date()
        let iso = ISO8601DateFormatter()
        func check(_ ok: @autoclosure () -> Bool, _ message: String) { if !ok() { print("FAIL \(message)"); exit(1) }; print("PASS \(message)") }
        let account = Account(label: "fixture", provider: .github)
        let repo = Repo(stub: "acme/site")

        // MARK: GitHub run -> state, one commit's runs -> one deploy
        func run(_ id: Int, _ status: String, _ conclusion: String? = nil, sha: String = "abc", event: String = "push", hoursAgo: Double = 1) -> Run {
            let created = iso.string(from: now.addingTimeInterval(-hoursAgo * 3600))
            let json = """
            {"id":\(id),"name":"Workflow \(id)","head_branch":"main","head_sha":"\(sha)","event":"\(event)","status":"\(status)",
             "conclusion":\(conclusion.map { "\"\($0)\"" } ?? "null"),"run_attempt":1,"created_at":"\(created)","run_started_at":"\(created)",
             "updated_at":"\(created)","html_url":"https://github.com/acme/site/actions/runs/\(id)","head_commit":{"message":"Ship it"}}
            """
            return try! JSONDecoder().decode(Run.self, from: Data(json.utf8))
        }
        func deploy(_ runs: [Run], pending: [Int: Pending] = [:]) -> Deploy {
            repo.project(runs: runs, pending: pending, account: account).latest[0]
        }
        check(run(1, "waiting").state == .waiting, "run status waiting maps to .waiting")
        check(["queued", "requested", "pending", "in_progress"].allSatisfy { run(1, $0).state == .building }, "queued, requested, pending and in_progress stay .building")
        check(deploy([run(1, "waiting"), run(2, "in_progress")]).state == .building, "group: an active build beats waiting")
        check(deploy([run(1, "waiting"), run(2, "completed", "failure")]).state == .failed, "group: a failure beats waiting")
        check(deploy([run(1, "waiting"), run(2, "completed", "success")]).state == .waiting, "group: waiting beats ready")
        check(deploy([run(1, "waiting"), run(2, "completed", "cancelled")]).state == .waiting, "group: waiting beats canceled")
        check(deploy([run(1, "completed", "success"), run(2, "completed", "cancelled")]).state == .ready, "group: ready beats canceled (unchanged)")
        let single = deploy([run(46136047985, "waiting", hoursAgo: 15 * 24)])
        check(single.url?.absoluteString == "https://github.com/acme/site/actions/runs/46136047985", "a single waiting run links to the run page (Review deployments)")
        check(repo.project(runs: [run(1, "waiting", event: "schedule")], account: account).latest.isEmpty, "a scheduled waiting run still isn't a deploy")

        // MARK: pending_deployments -> words
        func pending(_ json: String) -> Pending? {
            Pending(try! JSONDecoder().decode([PendingDeployment].self, from: Data(json.utf8)))
        }
        // The real shape (vercel/next.js run 46136047985): a custom rule, no reviewers, no timer.
        let rule = pending(#"[{"environment":{"id":1,"name":"bot-approved","html_url":"https://github.com/vercel/next.js/deployments/activity_log?environments_filter=bot-approved"},"wait_timer":0,"wait_timer_started_at":null,"current_user_can_approve":false,"reviewers":[]}]"#)
        check(rule?.short == "Waiting on rules" && rule?.detail == "Waiting on protection rules for bot-approved" && rule?.canApprove == false,
              "custom rule: \(rule.map(\.detail) ?? "nil")")
        let reviewers = pending(#"[{"environment":{"name":"production"},"wait_timer":0,"current_user_can_approve":false,"reviewers":[{"type":"User","reviewer":{"login":"octocat","id":1}},{"type":"Team","reviewer":{"slug":"ops","name":"Ops"}}]}]"#)
        check(reviewers?.detail == "Needs approval to deploy to production" && reviewers?.short == "Waiting for approval", "reviewers: needs approval to deploy to production")
        let timer = pending(#"[{"environment":{"name":"production"},"wait_timer":30,"wait_timer_started_at":"2026-12-13T00:00:00Z","current_user_can_approve":false,"reviewers":[]}]"#)
        check(timer?.detail == "Wait timer for production" && timer?.short == "Wait timer", "wait timer, no reviewers: wait timer for production")
        let mine = pending(#"[{"environment":{"name":"production"},"wait_timer":0,"current_user_can_approve":true,"reviewers":[{"type":"User","reviewer":{"login":"me"}}]}]"#)
        check(mine?.detail == "Needs approval to deploy to production · you can approve" && mine?.canApprove == true, "you can approve: said and stored")
        let two = pending(#"[{"environment":{"name":"staging"},"reviewers":[{"type":"User","reviewer":{}}]},{"environment":{"name":"production"},"wait_timer":5},{"environment":{"name":"staging"}}]"#)
        check(two?.detail == "Needs approval to deploy to staging, production", "two environments, deduped: \(two?.detail ?? "nil")")
        let nameless = pending(#"[{"wait_timer":0,"reviewers":[{"type":"User","reviewer":{}}]}]"#)
        check(nameless?.detail == "Needs approval to deploy", "no environment name: no dangling 'to'")
        check(pending("[]") == nil, "empty list: no detail")
        check(all(of: [rule, reviewers, timer, mine, two].compactMap { $0?.detail }) { $0.count <= 60 }, "every detail fits two caption lines")

        let held = run(7, "waiting")
        let withDetail = deploy([held], pending: [7: mine!])
        check(withDetail.waitingDetail == mine!.detail && withDetail.canApprove == true, "the deploy carries the detail and can-approve")
        check(withDetail.workflows?.first?.detail == "Waiting for approval", "the workflow line says Waiting for approval")
        let noDetail = deploy([held]) // the pending call failed (403, 404, network, decode) or wasn't made
        check(noDetail.state == .waiting && noDetail.waitingDetail == nil && noDetail.canApprove == nil && noDetail.workflows?.first?.detail == "Waiting",
              "no pending info: still waiting, workflow says Waiting, no detail")
        let mixed = deploy([held, run(8, "in_progress"), run(9, "completed", "success"), run(10, "completed", "failure")], pending: [7: mine!])
        check(mixed.state == .building && mixed.waitingDetail == nil && mixed.canApprove == nil, "a building group carries no waiting detail")
        check(mixed.workflows?.map(\.state) == [.building, .failed, .waiting, .ready], "workflow lines sort building, failed, waiting, ready")
        check(DeployFilter(query: "approve production").matches(withDetail) && DeployFilter(state: .waiting).matches(withDetail)
              && !DeployFilter(state: .building).matches(withDetail), "search finds the detail; the Waiting state filter matches")

        // MARK: cache compatibility
        let states = try JSONDecoder().decode([DeployState].self, from: Data("[0,1,2,3,4]".utf8))
        check(states == [.canceled, .ready, .building, .failed, .waiting], "raw values 0-3 decode unchanged, 4 decodes waiting")
        let encoded = String(data: try JSONEncoder().encode([DeployState.waiting, .failed]), encoding: .utf8)
        check(encoded == "[4,3]", "waiting encodes as 4, failed still 3")
        var old = try JSONSerialization.jsonObject(with: JSONEncoder().encode(withDetail)) as! [String: Any]
        old.removeValue(forKey: "waitingDetail"); old.removeValue(forKey: "canApprove")
        let cached = try JSONDecoder().decode(Deploy.self, from: JSONSerialization.data(withJSONObject: old))
        check(cached.id == withDetail.id && cached.state == .waiting && cached.waitingDetail == nil && cached.canApprove == nil, "a cached deploy without the new fields decodes")
        let roundTrip = try JSONDecoder().decode(Deploy.self, from: JSONEncoder().encode(withDetail))
        check(roundTrip == withDetail, "the new fields round-trip through the cache")

        // MARK: severity
        check(DeployState.canceled < .ready && DeployState.ready < .waiting && DeployState.waiting < .building && DeployState.building < .failed,
              "severity: canceled < ready < waiting < building < failed")
        check([DeployState.ready, .waiting, .building].max() == .building && [DeployState.ready, .waiting, .canceled].max() == .waiting,
              "max(): building if anything builds, else waiting")
        check(DeployState.waiting.label == "Waiting" && IconStyle.allCases.allSatisfy { $0.symbol(.waiting) == $0.symbol(.building) },
              "label Waiting; the icon uses the building symbol")

        // MARK: Store: rows, overall, headline
        func d(_ id: String, _ state: DeployState, project: String, minutesAgo: Double, startedAgo: Double? = nil, duration: TimeInterval? = nil,
               detail: String? = nil, canApprove: Bool? = nil, branch: String = "main", wf: [(String, DeployState)] = []) -> Deploy {
            var x = Deploy(id: id, provider: .github, projectID: project, projectName: project, accountLabel: "fixture", team: "acme",
                           state: state, isProduction: true, branch: branch, message: nil, createdAt: now.addingTimeInterval(-minutesAgo * 60),
                           startedAt: now.addingTimeInterval(-(startedAgo ?? minutesAgo * 60)), duration: duration,
                           url: URL(string: "https://github.com/acme/\(project)/actions/runs/1"), siteURL: nil, projectURL: nil)
            x.waitingDetail = detail
            x.canApprove = canApprove
            if !wf.isEmpty { x.workflows = wf.enumerated().map { DeployWorkflow(id: $0.offset, name: $0.element.0, state: $0.element.1, detail: "", attempt: 1, url: nil) } }
            return x
        }
        let store = FixtureStore()
        func set(_ projects: [String: [Deploy]]) {
            store.projects = projects.keys.sorted().map { Project(id: $0, name: $0, accountID: account.id, teamID: "acme/\($0)", team: "acme", latest: projects[$0]!) }
            store.selected = Set(projects.keys)
        }
        // An old run held for 15 days under a newer commit on its branch whose Deploy workflow shipped: settled.
        let heldWF: [(String, DeployState)] = [("CI", .ready), ("Deploy", .waiting)]
        set(["site": [d("new", .ready, project: "site", minutesAgo: 10, wf: [("CI", .ready), ("Deploy", .ready)]),
                      d("held", .waiting, project: "site", minutesAgo: 15 * 1440, wf: heldWF)]])
        check(store.rows.map(\.id) == ["new"] && store.overall == .ready && store.headline(at: now) == "Yep. All deployed.",
              "an older held run drops out once a newer commit on its branch ran the same workflow to success: \(store.rows.map(\.id))")
        set(["site": [d("new", .failed, project: "site", minutesAgo: 10, wf: [("CI", .failed), ("Deploy", .waiting)]),
                      d("held", .waiting, project: "site", minutesAgo: 60, wf: heldWF)]])
        check(store.rows.map(\.id) == ["new", "held"], "a newer commit failed on CI with its deploy also held: nothing shipped, kept")
        set(["site": [d("new", .ready, project: "site", minutesAgo: 10, wf: [("CI", .ready)]),
                      d("held", .waiting, project: "site", minutesAgo: 60, wf: heldWF)]])
        check(store.rows.map(\.id) == ["held", "new"], "a newer commit ready on CI only (deploy skipped): kept")
        set(["site": [d("new", .ready, project: "site", minutesAgo: 10, wf: [("CI", .ready), ("Deploy", .canceled)]),
                      d("held", .waiting, project: "site", minutesAgo: 60, wf: heldWF)]])
        check(store.rows.map(\.id) == ["held", "new"], "a newer canceled deploy run: kept")
        // Held on main under a newer preview branch deploy, or under a newer build on main that may be held too: kept.
        set(["site": [d("pr", .ready, project: "site", minutesAgo: 10, branch: "feature"), d("held", .waiting, project: "site", minutesAgo: 15 * 1440)]])
        check(store.rows.map(\.id) == ["held", "pr"], "rows keep an older waiting deploy when only other branches moved on, ranked above ready")
        check(store.overall == .waiting && store.showsIcon, "overall waiting; the hidden-when-idle icon shows")
        set(["site": [d("b2", .building, project: "site", minutesAgo: 1), d("held", .waiting, project: "site", minutesAgo: 60)]])
        check(store.rows.map(\.id) == ["b2", "held"], "a newer build on the same branch doesn't settle it yet")
        set(["site": [d("pr", .ready, project: "site", minutesAgo: 10, branch: "feature"), d("held", .waiting, project: "site", minutesAgo: 15 * 1440)]])
        check(!store.anyBuilding, "waiting isn't building: no 5s polling")
        check(store.headline(at: now) == "Not yet. site is waiting to deploy.", "headline, one waiting: \(store.headline(at: now))")
        set(["site": [d("held", .waiting, project: "site", minutesAgo: 60)], "docs": [d("held2", .waiting, project: "docs", minutesAgo: 30)]])
        check(store.headline(at: now) == "Not yet. 2 waiting to deploy.", "headline, two waiting")
        store.buildSamples["api"] = (0..<3).map { BuildEstimate.Sample(id: "s\($0)", createdAt: now, duration: 120) }
        set(["site": [d("held", .waiting, project: "site", minutesAgo: 60)], "api": [d("b", .building, project: "api", minutesAgo: 1, startedAgo: 60)]])
        check(store.headline(at: now) == "Not yet. 1 building, 1 waiting.", "headline, building and waiting: \(store.headline(at: now))")
        check(store.overall == .building && store.rows.map(\.id) == ["b", "held"], "overall building; the newer row first among in-progress")
        set(["api": [d("b", .building, project: "api", minutesAgo: 1, startedAgo: 60)]])
        check(store.headline(at: now) == "Not yet. 1 building, about 1m left.", "headline, one building alone keeps its estimate")
        set(["site": [d("f", .failed, project: "site", minutesAgo: 5, branch: "feature"), d("held", .waiting, project: "site", minutesAgo: 60)]])
        check(store.headline(at: now) == "Nope. site failed." && store.overall == .failed && store.rows.map(\.id) == ["f", "held"],
              "a failure outranks waiting in the headline, icon and rows")
        set(["site": [d("r", .ready, project: "site", minutesAgo: 5)]])
        check(store.overall == .ready && !store.showsIcon && store.headline(at: now) == "Yep. All deployed.", "nothing waiting: settled as before")

        // MARK: estimates after approval
        let waitingDeploy = d("w", .waiting, project: "api", minutesAgo: 3 * 1440)
        check(BuildEstimate.phase(waitingDeploy, typical: 120, at: now) == nil, "no estimate while waiting")
        let resumed = d("w", .building, project: "api", minutesAgo: 3 * 1440) // GitHub keeps the 3-day-old start
        check(BuildEstimate.phase(resumed, typical: 120, at: now) == .overdue(usual: 120), "without the resume time it would read overdue")
        check(BuildEstimate.phase(resumed, typical: 120, at: now, resumedAt: now.addingTimeInterval(-60)) == .left(60), "counted from the resume: 1m left")
        check(BuildEstimate.phase(d("x", .building, project: "api", minutesAgo: 1, startedAgo: 30), typical: 120, at: now, resumedAt: now.addingTimeInterval(-3600)) == .left(90),
              "an older resume time never moves a later start back")

        let estimates = FixtureStore()
        estimates.buildSamples["api"] = (0..<3).map { BuildEstimate.Sample(id: "s\($0)", createdAt: now.addingTimeInterval(-Double($0) * 3600), duration: 120) }
        estimates.selected = ["api"]
        func poll(_ deploys: [Deploy], at time: Date = now) {
            estimates.projects = [Project(id: "api", name: "api", accountID: account.id, teamID: "acme/api", team: "acme", latest: deploys)]
            estimates.trackWaits(at: time)
            estimates.learnBuildTimes()
        }
        poll([waitingDeploy], at: now.addingTimeInterval(-120))
        poll([resumed], at: now.addingTimeInterval(-60))
        check(estimates.resumedAt["w"] == now.addingTimeInterval(-60), "waiting then building: the resume time is remembered")
        check(estimates.buildPhase(resumed, at: now) == .left(60), "Store.buildPhase counts from the resume")
        poll([resumed], at: now)
        check(estimates.resumedAt["w"] == now.addingTimeInterval(-60), "the resume time stays put on later polls")
        poll([d("w", .waiting, project: "api", minutesAgo: 3 * 1440)])
        check(estimates.resumedAt["w"] == nil, "paused again (a second environment): resume time cleared")
        poll([d("w", .ready, project: "api", minutesAgo: 3 * 1440, duration: 3 * 86_400)])
        check(estimates.buildSamples["api"]?.contains { $0.id == "w" } == false && estimates.typicalBuildTime("api") == 120,
              "a deploy that waited isn't learned as a build time")
        poll([d("plain", .ready, project: "api", minutesAgo: 5, duration: 90), d("w", .ready, project: "api", minutesAgo: 3 * 1440, duration: 3 * 86_400)])
        check(estimates.buildSamples["api"]?.map(\.id).contains("plain") == true && estimates.buildSamples["api"]?.map(\.id).contains("w") == false,
              "one that never waited still is")
        poll([d("plain", .ready, project: "api", minutesAgo: 5, duration: 90)])
        check(estimates.waited.isEmpty && estimates.resumedAt.isEmpty, "out of view: forgotten")

        // MARK: notifications
        let n = FixtureStore()
        func pass(_ deploys: [Deploy]) {
            n.projects = [Project(id: "site", name: "site", accountID: account.id, teamID: "acme/site", team: "acme", latest: deploys)]
            n.selected = ["site"]
            n.justFinished = false
            n.notifyFinished()
        }
        let approvable = "Needs approval to deploy to production · you can approve"
        pass([d("a", .ready, project: "site", minutesAgo: 30)]) // first look: the project becomes known
        delivered = []
        pass([d("b", .building, project: "site", minutesAgo: 1), d("a", .ready, project: "site", minutesAgo: 30)])
        pass([d("b", .waiting, project: "site", minutesAgo: 1, detail: approvable, canApprove: true), d("a", .ready, project: "site", minutesAgo: 30)])
        check(delivered.count == 1 && delivered[0].content.subtitle == "Waiting for your approval." && delivered[0].content.body == approvable
              && delivered[0].content.title == "site", "building -> waiting you can approve: one notification, detail as the body")
        check(delivered[0].content.categoryIdentifier.isEmpty && delivered[0].content.userInfo["url"] as? String == "https://github.com/acme/site/actions/runs/1"
              && !n.justFinished, "no buttons, clicking opens the run, and it isn't a landing")
        pass([d("b", .waiting, project: "site", minutesAgo: 1, detail: approvable, canApprove: true), d("a", .ready, project: "site", minutesAgo: 30)])
        check(delivered.count == 1, "still waiting next poll: no repeat")
        pass([d("c", .waiting, project: "site", minutesAgo: 0.5, detail: approvable, canApprove: true), d("b", .waiting, project: "site", minutesAgo: 1, detail: approvable, canApprove: true)])
        check(delivered.count == 2 && delivered[1].identifier == "c", "brand new and already waiting on a known project: asks")
        pass([d("e", .waiting, project: "site", minutesAgo: 0.4, detail: "Needs approval to deploy to production", canApprove: false)])
        pass([d("f", .waiting, project: "site", minutesAgo: 0.3, canApprove: nil)])
        check(delivered.count == 2, "can't approve, or unknown: no notification")
        n.notifyApproval = false
        pass([d("g", .building, project: "site", minutesAgo: 0.2)])
        pass([d("g", .waiting, project: "site", minutesAgo: 0.2, detail: approvable, canApprove: true)])
        check(delivered.count == 2, "toggle off: no notification")
        n.notifyApproval = true
        let fresh = FixtureStore()
        fresh.projects = [Project(id: "site", name: "site", accountID: account.id, teamID: "acme/site", team: "acme",
                                  latest: [d("old", .waiting, project: "site", minutesAgo: 15 * 1440, detail: approvable, canApprove: true)])]
        fresh.selected = ["site"]
        fresh.notifyFinished(); fresh.notifyFinished()
        check(delivered.count == 2, "waiting since before launch: no notification on the first or second pass")

        // Watching through a pause, and the finish after it.
        n.watched = ["h"]
        pass([d("h", .building, project: "site", minutesAgo: 0.1)])
        pass([d("h", .waiting, project: "site", minutesAgo: 0.1, canApprove: false)])
        check(n.watched == ["h"] && delivered.count == 2 && !n.justFinished, "a watched deploy that starts waiting stays watched, nothing posted")
        n.notifyReady = false
        pass([d("h", .ready, project: "site", minutesAgo: 0.1)])
        check(n.watched.isEmpty && delivered.count == 3 && delivered[2].content.subtitle == "Yep, it's live." && n.justFinished,
              "waiting -> ready finishes the watch and posts")
        pass([d("i", .waiting, project: "site", minutesAgo: 0.05, canApprove: false), d("h", .ready, project: "site", minutesAgo: 0.1)])
        pass([d("i", .failed, project: "site", minutesAgo: 0.05), d("h", .ready, project: "site", minutesAgo: 0.1)])
        check(delivered.count == 4 && delivered[3].content.subtitle == "Build failed. Click to see why." && n.justFinished,
              "waiting -> failed counts as a finish (failure notification)")
        n.notifyReady = true
        pass([d("j", .waiting, project: "site", minutesAgo: 0.02, canApprove: false)])
        pass([d("j", .ready, project: "site", minutesAgo: 0.02)])
        check(delivered.count == 5 && n.justFinished, "waiting -> production ready notifies like building -> ready")
        // Re-run of a deploy that shipped, or a deploy workflow chained after CI on the same commit: ready -> waiting.
        pass([d("j", .waiting, project: "site", minutesAgo: 0.02, detail: approvable, canApprove: true)])
        check(delivered.count == 6 && delivered[5].content.subtitle == "Waiting for your approval.", "ready -> waiting you can approve asks too")
        pass([d("j", .failed, project: "site", minutesAgo: 0.02)])
        pass([d("j", .waiting, project: "site", minutesAgo: 0.02, detail: approvable, canApprove: true)])
        check(delivered.count == 8 && delivered[7].content.subtitle == "Waiting for your approval.", "failed -> waiting (re-run) asks again")
    }
    static func all<T>(of items: [T], _ ok: (T) -> Bool) -> Bool { items.allSatisfy(ok) }
}
'''.replace('METHODS', methods).replace('NOTIFICATION', notification)

# The real refresh(), with an in-memory provider that counts what it's asked for (synthetic types, like monitoring-proof).
refresh_fixture = r'''
import Foundation
struct TeamRef: Hashable { let id: String; let name: String }
enum DeployState { case failed, ready, building, waiting }
struct Deploy { let id: String; let state: DeployState }
struct Project { let id: String; let accountID: UUID; let teamID: String; let latest: [Deploy] }
struct Result { var projects: [Project]; var unreachable: [TeamRef]; var rateLimited: Bool }
struct Provider { func client(token: String) -> Client { Client() } }
struct Account { let id: UUID; let provider = Provider(); var tokenExpires: Date? }
var asked: [Set<String>] = []
struct Client { func projects(account: Account, teams: Set<String>, discover: Bool) async throws -> Result { asked.append(teams); return fixtureResult } }
enum AppError: Error { case network; var isAuth: Bool { false }; var isRateLimit: Bool { false }; func message(tokenExpires: Date?) -> String { "network" } }
enum Keychain { static func get(_ id: UUID) -> String? { "synthetic" } }
struct Ack: Hashable { let accountID: UUID; let projectID: String; let deploymentID: String }
var fixtureResult = Result(projects: [], unreachable: [], rateLimited: false)
@MainActor final class FixtureStore {
    var refreshing = false; var lastFull: Date?; var lastPicked: Date?; var lastAttempt: Date?
    var accounts: [Account] = []; var projects: [Project] = []; var selected: Set<String> = []
    var credentialVersions: [UUID: Int] = [:]; var backoff: [UUID: Date] = [:]
    var errors: [UUID: String] = [:]; var accountErrors: [UUID: String] = [:]
    var fullUnreachable: [UUID: [TeamRef]] = [:]; var lastSuccessfulChecks: [UUID: Date] = [:]
    var acknowledgedFailures: Set<Ack> = []; var known: Set<String>?
    func tracked(_ project: Project) -> [Deploy] { project.latest }
    func autoPick(_ projects: [Project], account: Account, client: Client, version: Int) async -> (projects: [Project], unreachable: [TeamRef], rateLimited: Bool) { (projects, [], false) }
    static func unreachableMessage(_ teams: [TeamRef]) -> String? { nil }
    static func writeCache(_ projects: [Project], successfulChecks: [UUID: Date]) {}
    func checkTokens() async {}
    func notifyFinished() {}; func updateWobble() {}; func learnBuildTimes() {}; func trackWaits() {}; func checkStuck(fresh: Set<String>) {}
    REFRESH
}
@main struct Proof {
 @MainActor static func main() async {
    func check(_ ok: @autoclosure () -> Bool, _ message: String) { if !ok() { print("FAIL \(message)"); exit(1) }; print("PASS \(message)") }
    let store = FixtureStore(), id = UUID()
    store.accounts = [Account(id: id)]
    let held = Project(id: "held", accountID: id, teamID: "acme/held", latest: [Deploy(id: "w", state: .waiting)])
    let busy = Project(id: "busy", accountID: id, teamID: "acme/busy", latest: [Deploy(id: "b", state: .building)])
    store.projects = [held, busy]; store.selected = ["held", "busy"]
    fixtureResult = Result(projects: [held, busy], unreachable: [], rateLimited: false)
    store.lastFull = Date(); store.lastPicked = Date() // inside both windows: the next pass is a quick one
    await store.refresh()
    check(asked == [["acme/busy"]], "quick pass asks only for the building repo, not the waiting one (\(asked))")
    asked = []
    store.projects = [held]; store.selected = ["held"]
    store.lastPicked = Date()
    await store.refresh()
    check(asked.isEmpty, "quick pass with only a waiting repo asks nothing")
    store.lastPicked = Date().addingTimeInterval(-120)
    await store.refresh()
    check(asked == [["acme/held"]], "the normal 60s pass still reads the waiting repo")
 }
}
'''.replace('REFRESH', extract('func refresh(full: Bool = false) async'))

with tempfile.TemporaryDirectory(prefix='deployedyet-waiting-proof-') as tmp:
    path = Path(tmp)
    (path / 'proof.swift').write_text(models + '\n' + github + '\n' + fixture)
    subprocess.run(['swiftc', '-parse-as-library', str(path / 'proof.swift'), '-o', str(path / 'proof')], check=True)
    subprocess.run([str(path / 'proof')], check=True)
    (path / 'refresh.swift').write_text(refresh_fixture)
    subprocess.run(['swiftc', '-parse-as-library', str(path / 'refresh.swift'), '-o', str(path / 'refresh')], check=True)
    subprocess.run([str(path / 'refresh')], check=True)
