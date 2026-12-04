#!/usr/bin/env python3
"""Compile the real notification categories, button handling and Acknowledge path with synthetic deploys.

Posts no notifications, touches no user defaults, Keychain or network: the store is an in-memory fixture
around the production methods.
"""
from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parents[2]
source = (root / 'app/Sources/Store.swift').read_text()

def extract(start, text=source):
    pos = text.index(start)
    brace = text.index('{', pos)
    depth, end = 1, brace + 1
    while depth:
        depth += (text[end] == '{') - (text[end] == '}')
        end += 1
    return text[pos:end]

notification = extract('enum DeployNotification')
methods = '\n'.join(extract(name) for name in [
    'private struct FailureAcknowledgement', 'private func acknowledgement(for',
    'func isAcknowledged(', 'func acknowledgeFailure(',
]).replace('private struct', 'struct', 1) # the fixture reads the set from outside
fixture = r'''
import Foundation
import UserNotifications

final class FixtureStore {
    var projects: [Project] = []
    var acknowledgedFailures: Set<FailureAcknowledgement> = []
    var wobbles = 0
    func updateWobble() { wobbles += 1 }
    METHODS
}

@main struct Proof {
    static func main() {
        func check(_ ok: @autoclosure () -> Bool, _ message: String) { if !ok() { fatalError(message) }; print("PASS \(message)") }
        func deploy(_ id: String, _ state: DeployState, project: String = "app", site: String? = "https://app.example.com",
                    page: String? = "https://dash.example.com/\(UUID().uuidString)") -> Deploy {
            Deploy(id: id, provider: .vercel, projectID: project, projectName: project, accountLabel: "fixture", team: "team",
                   state: state, isProduction: true, branch: "main", message: nil, createdAt: Date(), startedAt: Date(),
                   duration: nil, url: page.flatMap(URL.init(string:)), siteURL: site.flatMap(URL.init(string:)), projectURL: nil)
        }

        // Which buttons each notification gets.
        let failed = deploy("failed", .failed)
        let live = deploy("live", .ready)
        let noSite = deploy("no-site", .ready, site: nil)
        let fileSite = deploy("file-site", .ready, site: "file:///etc/passwd")
        let httpSite = deploy("http-site", .ready, site: "http://app.example.com")
        check(DeployNotification.category(for: failed) == DeployNotification.failedCategory, "failed deploy gets Acknowledge")
        check(DeployNotification.category(for: live) == DeployNotification.liveCategory, "live deploy with https site gets Open Site")
        check(DeployNotification.category(for: noSite) == nil, "live deploy without a site gets no buttons")
        check(DeployNotification.category(for: fileSite) == nil && DeployNotification.category(for: httpSite) == nil,
              "live deploy with a non-https site gets no buttons")
        let categories = Dictionary(uniqueKeysWithValues: DeployNotification.categories.map { ($0.identifier, $0.actions.map(\.identifier)) })
        check(categories == [DeployNotification.failedCategory: [DeployNotification.acknowledgeAction],
                             DeployNotification.liveCategory: [DeployNotification.openSiteAction]],
              "registered categories hold exactly one action each")

        // What each click does, through the same userInfo the app posts.
        let failedInfo = DeployNotification.userInfo(for: failed) as [AnyHashable: Any]
        let liveInfo = DeployNotification.userInfo(for: live) as [AnyHashable: Any]
        check(DeployNotification.response(action: UNNotificationDefaultActionIdentifier, userInfo: failedInfo) == .open(failed.url!),
              "clicking a failed banner still opens the deploy page")
        check(DeployNotification.response(action: UNNotificationDefaultActionIdentifier, userInfo: liveInfo) == .open(live.url!),
              "clicking a live banner still opens the deploy page, not the site")
        check(DeployNotification.response(action: DeployNotification.openSiteAction, userInfo: liveInfo) == .open(live.siteURL!),
              "Open Site opens the site")
        check(DeployNotification.response(action: DeployNotification.acknowledgeAction, userInfo: failedInfo)
              == .acknowledge(projectID: "app", deployID: "failed"), "Acknowledge names the failed deploy and its project")
        let unsafe = DeployNotification.userInfo(for: deploy("unsafe", .ready, site: "file:///etc/passwd", page: "javascript:alert(1)")) as [AnyHashable: Any]
        check(DeployNotification.response(action: UNNotificationDefaultActionIdentifier, userInfo: unsafe) == nil
              && DeployNotification.response(action: DeployNotification.openSiteAction, userInfo: unsafe) == nil,
              "non-https URLs are never opened")
        check(DeployNotification.response(action: UNNotificationDismissActionIdentifier, userInfo: failedInfo) == nil
              && DeployNotification.response(action: DeployNotification.acknowledgeAction, userInfo: [:]) == nil,
              "dismiss and malformed Acknowledge do nothing")

        // Acknowledge from a notification: the right deploy, once, never undone.
        let store = FixtureStore()
        let account = UUID()
        let other = deploy("other-failed", .failed, project: "web")
        store.projects = [Project(id: "app", name: "app", accountID: account, teamID: "team", team: "team", latest: [failed, live]),
                          Project(id: "web", name: "web", accountID: account, teamID: "team", team: "team", latest: [other])]
        store.acknowledgeFailure(projectID: "app", deployID: "failed")
        check(store.isAcknowledged(failed) && !store.isAcknowledged(other) && store.acknowledgedFailures.count == 1,
              "acknowledges exactly that failure")
        check(store.wobbles == 1, "acknowledging refreshes the icon")
        store.acknowledgeFailure(projectID: "app", deployID: "failed")
        check(store.isAcknowledged(failed) && store.acknowledgedFailures.count == 1 && store.wobbles == 1,
              "a second Acknowledge is a no-op, never an un-acknowledge")
        store.acknowledgeFailure(projectID: "app", deployID: "gone")
        store.acknowledgeFailure(projectID: "app", deployID: "live")
        store.acknowledgeFailure(projectID: "app", deployID: "other-failed") // right id, wrong project
        store.acknowledgeFailure(projectID: "missing", deployID: "failed")
        check(store.acknowledgedFailures.count == 1 && store.wobbles == 1, "unknown, non-failed and mismatched ids are ignored")
    }
}
'''.replace('METHODS', methods)

with tempfile.TemporaryDirectory(prefix='deployedyet-notification-proof-') as tmp:
    path = Path(tmp)
    (path / 'Proof.swift').write_text(fixture)
    (path / 'Notification.swift').write_text('import Foundation\nimport UserNotifications\n' + notification)
    models = (root / 'app/Sources/Models.swift').read_text()
    models = models.replace(extract('func client(token:', models), '')
    (path / 'Models.swift').write_text(models)
    files = [str(path / name) for name in ('Models.swift', 'Notification.swift', 'Proof.swift')]
    subprocess.run(['swiftc', *files, '-o', str(path / 'proof')], check=True)
    subprocess.run([str(path / 'proof')], check=True)
