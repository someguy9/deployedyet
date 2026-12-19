#!/usr/bin/env python3
"""Host the real Settings account pane (AccountPane) and the real menu (MenuView's monitoring status) with token expiry
dates, and capture PNGs in light and dark.

Captures: the account pane with a token 3 days from expiry (warning), 40 days out (secondary), already expired (with
the expired-token error) and unknown (no line); the menu with one token expiring (collapsed and expanded monitoring), two
expiring, and none. The Store stub runs the production rows, overall and headline code from Store.swift on synthetic
deploys; nothing reads user defaults, posts notifications or contacts a provider. Checks the headline and badge state
don't move for an expiring token and that captures differ; look at the PNGs to judge layout. Needs a logged-in macOS
session. Output: /private/tmp/deployedyet-token-expiry-capture/ (or the folder given as the first argument).
"""
from pathlib import Path
import subprocess
import sys
import tempfile

# Some Xcode installs leave SwiftUI's macro plugins (@State) off swiftc's default search path.
plugins = Path(subprocess.run(['xcode-select', '-p'], capture_output=True, text=True).stdout.strip(),
               'Platforms/MacOSX.platform/Developer/usr/lib/swift/host/plugins')
swiftc = ['swiftc', *(['-plugin-path', str(plugins)] if plugins.is_dir() else [])]
root = Path(__file__).resolve().parents[2] / 'app/Sources'
out = Path(sys.argv[1] if len(sys.argv) > 1 else '/private/tmp/deployedyet-token-expiry-capture')

def block(source, start):
    """The declaration starting at `start`, through its matching closing brace."""
    pos = source.index(start)
    depth, end = 0, source.index('{', pos)
    while True:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
        if depth == 0:
            return source[pos:end]

menu_source = (root / 'MenuView.swift').read_text()
menu = '\n\n'.join(block(menu_source, s) for s in [
    'struct MenuView', 'struct StatusIcon', 'struct StatusBadge', 'struct DeployRow', 'extension Date {',
    '@MainActor func openDeploy', 'struct WindowReader'])
# The monitoring disclosure starts collapsed; the harness also opens it.
expanded_flag = '@State private var showMonitoring = false'
assert expanded_flag in menu
menu = menu.replace(expanded_flag, '@State private var showMonitoring = monitoringExpanded')
settings_source = (root / 'SettingsView.swift').read_text()
pane = '\n\n'.join(block(settings_source, s).replace('private struct', 'struct', 1)
                   for s in ['private struct AccountPane', 'private struct ProjectToggle'])
store_source = (root / 'Store.swift').read_text()
store_methods = '\n'.join(block(store_source, s) for s in [
    'var rows: [Deploy]', 'var recentFetchedRows: [Deploy]', 'func needsFailureAttention(', 'private func tracked(',
    'var overall: DeployState?', 'var headline: String', 'func headline(at now: Date)', 'func typicalBuildTime(', 'func buildPhase(',
])
models = (root / 'Models.swift').read_text()
models = models.replace(block(models, 'func client(token:'), '')

stubs = r'''
import SwiftUI

nonisolated(unsafe) var monitoringExpanded = false

@Observable @MainActor final class Store {
    var accounts: [Account] = []
    var projects: [Project] = []
    var selected: Set<String> = []
    var buildSamples: [String: [BuildEstimate.Sample]] = [:]
    var resumedAt: [String: Date] = [:]
    var monitoringDegraded: Bool { !errors.isEmpty }
    var lastSuccessfulChecks: [UUID: Date] = [:]
    var errors: [UUID: String] = [:]
    var backoff: [UUID: Date] = [:]
    var refreshing = false
    var watched: Set<String> = []
    var trackPreviews = true
    var productionOnly: Set<String> = []
    var menuOpen = true
    func refreshNow() async {}
    func refresh(full: Bool = false) async {}
    func rename(_ id: UUID, to label: String) {}
    func finishRename(_ id: UUID) {}
    func replaceToken(for account: Account, token: String) async throws {}
    func removeAccount(_ account: Account) {}
    func isAcknowledged(_ d: Deploy) -> Bool { false }
    func toggleWatch(_ id: String) {}
    func toggleProductionOnly(_ id: String) {}
    func toggleFailureAcknowledgement(_ d: Deploy) {}
    func untrack(_ id: String) {}
    STORE_METHODS
}

final class Analytics {
    enum Scope { case all, single }
    enum Event {
        case deploymentOpened, projectFilterUsed, projectsChanged
        case projectGroupToggled(expanded: Bool, scope: Scope)
        case projectsBulkSelected(selected: Bool, filtered: Bool, count: Int)
    }
    static let shared = Analytics()
    func capture(_ event: Event) {}
}
@MainActor enum SettingsWindow { static func show(_ store: Store, account: UUID? = nil) {} }
struct ProviderLogo: View {
    let provider: Provider
    var size: CGFloat = 16
    var body: some View { Circle().fill(provider.tint).frame(width: size, height: size) }
}
@MainActor func openAndClose(_ url: URL?) {}
@MainActor func closeMenu() {}
'''.replace('STORE_METHODS', store_methods)

main = r'''
import SwiftUI

MainActor.assumeIsolated {
    let app = NSApplication.shared
    app.setActivationPolicy(.accessory)
    let outDir = URL(fileURLWithPath: CommandLine.arguments[1])
    let now = Date()
    let day: TimeInterval = 86_400
    let store = Store()
    var github = Account(label: "octo", provider: .github)
    var vercel = Account(label: "Acme", provider: .vercel)
    let cloudflare = Account(label: "Acme Cloudflare", provider: .cloudflare)
    func project(_ name: String, _ account: Account, _ state: DeployState, minutesAgo: Double) -> Project {
        let d = Deploy(id: name, provider: account.provider, projectID: name, projectName: name, accountLabel: account.label, team: "acme",
                       state: state, isProduction: true, branch: "main", message: "Ship it",
                       createdAt: now.addingTimeInterval(-minutesAgo * 60), startedAt: now.addingTimeInterval(-minutesAgo * 60),
                       duration: state == .ready ? 48 : nil, url: nil, siteURL: nil, projectURL: nil, commit: "a1b2c3d4e5f6")
        return Project(id: name, name: name, accountID: account.id, teamID: "acme", team: "acme", latest: [d])
    }
    store.projects = [project("site", github, .ready, minutesAgo: 30), project("web", vercel, .ready, minutesAgo: 90),
                      project("blog", cloudflare, .ready, minutesAgo: 200)]
    store.selected = Set(store.projects.map(\.id))
    for account in [github, vercel, cloudflare] { store.lastSuccessfulChecks[account.id] = now.addingTimeInterval(-120) }

    @MainActor func capture(_ host: NSView, _ window: NSWindow, _ name: String, dark: Bool) async -> Data {
        window.appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
        try? await Task.sleep(for: .milliseconds(700))
        host.layoutSubtreeIfNeeded()
        let size = host.fittingSize.height > 0 ? host.fittingSize : host.bounds.size
        let bounds = NSRect(x: 0, y: host.bounds.height - size.height, width: size.width, height: size.height)
        let rep = host.bitmapImageRepForCachingDisplay(in: bounds)!
        host.cacheDisplay(in: bounds, to: rep)
        let png = rep.representation(using: .png, properties: [:])!
        let file = outDir.appendingPathComponent("token-expiry-\(name)-\(dark ? "dark" : "light").png")
        try! png.write(to: file)
        print("wrote \(file.path)")
        return png
    }
    @MainActor func menu(_ name: String, expanded: Bool = false) async -> Data {
        monitoringExpanded = expanded
        let host = NSHostingView(rootView: MenuView().environment(store).background(Color(nsColor: .windowBackgroundColor)))
        let panel = NSPanel(contentRect: NSRect(x: 200, y: 200, width: 380, height: 700), styleMask: [.titled], backing: .buffered, defer: false)
        panel.contentView = host
        panel.orderFront(nil)
        let light = await capture(host, panel, "menu-\(name)", dark: false)
        _ = await capture(host, panel, "menu-\(name)", dark: true)
        panel.orderOut(nil)
        return light
    }
    @MainActor func settings(_ name: String, _ account: Account) async -> Data {
        // Settings is 860 wide with a 250 sidebar and a 1pt divider.
        let host = NSHostingView(rootView: AccountPane(account: account) {}.environment(store).frame(width: 609, height: 360))
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 609, height: 360), styleMask: [.titled], backing: .buffered, defer: false)
        window.contentView = host
        window.orderFront(nil)
        let light = await capture(host, window, "settings-\(name)", dark: false)
        _ = await capture(host, window, "settings-\(name)", dark: true)
        window.orderOut(nil)
        return light
    }

    Task { @MainActor in
        // No expiry known anywhere: the baseline.
        store.accounts = [github, vercel, cloudflare]
        let calmHeadline = store.headline(at: now), calmOverall = store.overall
        let calm = await menu("none")
        let unknown = await settings("unknown", github)

        github.tokenExpires = now.addingTimeInterval(3 * day + 3600)
        store.accounts = [github, vercel, cloudflare]
        print("menu line: \(TokenExpiry.menuLine(github, now: now) ?? "nil")")
        guard store.headline(at: now) == calmHeadline, store.overall == calmOverall, !store.monitoringDegraded else {
            print("FAIL an expiring token moved the headline or icon state"); exit(1)
        }
        print("PASS headline stays \"\(calmHeadline)\" and the icon state stays \(calmOverall.map { "\($0.label)" } ?? "nil")")
        let one = await menu("one")
        let oneOpen = await menu("one-expanded", expanded: true)
        let soon = await settings("soon", github)

        vercel.tokenExpires = now.addingTimeInterval(5 * day + 3600)
        store.accounts = [github, vercel, cloudflare]
        let two = await menu("two")

        var far = vercel
        far.tokenExpires = now.addingTimeInterval(40 * day)
        store.accounts = [github, far, cloudflare]
        let later = await settings("far", far)

        var expired = github
        expired.tokenExpires = now.addingTimeInterval(-7 * day)
        store.accounts = [expired, far, cloudflare]
        store.errors[expired.id] = AppError.http(401, .github).message(tokenExpires: expired.tokenExpires)
        print("error: \(store.errors[expired.id]!)")
        let gone = await settings("expired", expired)

        guard Set([calm, one, oneOpen, two]).count == 4, Set([unknown, soon, later, gone]).count == 4 else {
            print("FAIL captures identical"); exit(1)
        }
        print("PASS token expiry captures")
        exit(0)
    }
    app.run()
}
'''

out.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory(prefix='deployedyet-token-expiry-capture-') as tmp:
    files = {'main.swift': main, 'Stubs.swift': stubs, 'Models.swift': models, 'Menu.swift': 'import SwiftUI\n' + menu,
             'Settings.swift': 'import SwiftUI\n' + pane}
    for name, text in files.items():
        Path(tmp, name).write_text(text)
    build = subprocess.run([*swiftc, '-o', 'harness', *files], cwd=tmp, capture_output=True, text=True)
    assert build.returncode == 0, build.stderr
    result = subprocess.run(['./harness', str(out)], cwd=tmp, capture_output=True, text=True, timeout=180)
print(result.stdout, end='')
sys.exit(result.returncode)
