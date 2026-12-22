#!/usr/bin/env python3
"""Host the real menu (MenuView, DeployRow, header) and the real "Notify me when" section with deploys waiting for
approval, and capture PNGs in light and dark.

Captures: a mixed menu (failed with a reason, waiting with and without detail, building, ready) to compare the waiting
rows against failed ones; one waiting deploy (headline "is waiting to deploy"); two waiting; building + waiting; a
waiting row with its workflows expanded; and the Notify section with the approval toggle.
The Store stub runs the production rows, overall, headline and buildPhase code from Store.swift on synthetic deploys;
nothing reads user defaults, posts notifications or contacts a provider. Checks the headlines and that captures differ;
look at the PNGs to judge layout. Needs a logged-in macOS session.
Output: /private/tmp/deployedyet-waiting-capture/ (or the folder given as the first argument).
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
out = Path(sys.argv[1] if len(sys.argv) > 1 else '/private/tmp/deployedyet-waiting-capture')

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
section = block((root / 'SettingsView.swift').read_text(), 'private struct NotifySection').replace('private ', '')
store_source = (root / 'Store.swift').read_text()
store_methods = '\n'.join(block(store_source, s) for s in [
    'var rows: [Deploy]', 'var recentFetchedRows: [Deploy]', 'func needsFailureAttention(', 'private func tracked(',
    'var overall: DeployState?', 'var headline: String', 'func headline(at now: Date)', 'func typicalBuildTime(', 'func buildPhase(',
])
models = (root / 'Models.swift').read_text()
models = models.replace(block(models, 'func client(token:'), '')

stubs = r'''
import SwiftUI

@Observable @MainActor final class Store {
    var accounts = [Account(label: "Fixture", provider: .github)]
    var projects: [Project] = []
    var selected: Set<String> = []
    var buildSamples: [String: [BuildEstimate.Sample]] = [:]
    var resumedAt: [String: Date] = [:]
    var monitoringDegraded = false
    var lastSuccessfulChecks: [UUID: Date] = [:]
    var errors: [UUID: String] = [:]
    var backoff: [UUID: Date] = [:]
    var refreshing = false
    var watched: Set<String> = []
    var trackPreviews = true
    var productionOnly: Set<String> = []
    var menuOpen = true
    var notifyFailed = true
    var notifyReady = true
    var notifyApproval = true
    var notifyTokenExpiry = true
    var notifyStuck = true
    func refreshNow() async {}
    func isAcknowledged(_ d: Deploy) -> Bool { false }
    func toggleWatch(_ id: String) {}
    func toggleProductionOnly(_ id: String) {}
    func toggleFailureAcknowledgement(_ d: Deploy) {}
    func untrack(_ id: String) {}
    STORE_METHODS
}

final class Analytics {
    enum Event { case deploymentOpened }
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
import UserNotifications

MainActor.assumeIsolated {
    let app = NSApplication.shared
    app.setActivationPolicy(.accessory)
    let outDir = URL(fileURLWithPath: CommandLine.arguments[1])
    let now = Date()
    let store = Store()
    @MainActor func deploy(_ name: String, _ state: DeployState, minutesAgo: Double, message: String, provider: Provider = .github,
                           waiting: String? = nil, failure: String? = nil, duration: TimeInterval? = nil,
                           workflows: [DeployWorkflow]? = nil) -> Project {
        var d = Deploy(id: name, provider: provider, projectID: name, projectName: name, accountLabel: "fixture", team: "acme",
                       state: state, isProduction: true, branch: "main", message: message,
                       createdAt: now.addingTimeInterval(-minutesAgo * 60), startedAt: now.addingTimeInterval(-minutesAgo * 60),
                       duration: duration, url: nil, siteURL: nil, projectURL: nil, commit: "a1b2c3d4e5f6")
        d.waitingDetail = waiting
        d.failureDetail = failure
        d.workflows = workflows
        return Project(id: name, name: name, accountID: store.accounts[0].id, teamID: "acme/\(name)", team: "acme", latest: [d])
    }
    let all = [
        deploy("checkout", .failed, minutesAgo: 8, message: "Deploy: Bump stripe-node", provider: .vercel, failure: "Domain could not be assigned (ALIAS_FAILED)"),
        deploy("marketing-site", .waiting, minutesAgo: 15 * 1440, message: "Deploy: Update pricing copy",
               waiting: "Needs approval to deploy to production · you can approve"),
        deploy("docs", .waiting, minutesAgo: 42, message: "Release: Fix search ranking"),
        deploy("api", .building, minutesAgo: 1.3, message: "CI: Add rate limit headers"),
        deploy("blog", .ready, minutesAgo: 90, message: "Deploy: New post", provider: .cloudflare, duration: 48),
        deploy("customer-dashboard-internal-admin-tools", .waiting, minutesAgo: 3 * 60, message: "Deploy to staging and production",
               waiting: "Waiting on protection rules for staging-approved, production-approved"),
    ]
    let workflowsDeploy = deploy("marketing-site", .waiting, minutesAgo: 15 * 1440, message: "3 workflows: Update pricing copy",
        waiting: "Needs approval to deploy to production · you can approve",
        workflows: [DeployWorkflow(id: 1, name: "Deploy", state: .waiting, detail: "Waiting for approval", attempt: 1, url: nil),
                    DeployWorkflow(id: 2, name: "CI", state: .ready, detail: "Ready", attempt: 1, url: nil),
                    DeployWorkflow(id: 3, name: "Lint", state: .ready, detail: "Ready", attempt: 1, url: nil)]).latest[0]

    let host = NSHostingView(rootView: MenuView().environment(store).background(Color(nsColor: .windowBackgroundColor)))
    let panel = NSPanel(contentRect: NSRect(x: 200, y: 200, width: 380, height: 900), styleMask: [.titled], backing: .buffered, defer: false)
    panel.contentView = host
    panel.orderFront(nil)

    @MainActor func capture(_ view: NSView, _ name: String, dark: Bool, window: NSWindow) async -> Data {
        window.appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
        try? await Task.sleep(for: .milliseconds(700))
        view.layoutSubtreeIfNeeded()
        let size = view.fittingSize.height > 0 ? view.fittingSize : view.bounds.size
        let bounds = NSRect(x: 0, y: view.bounds.height - size.height, width: size.width, height: size.height)
        let rep = view.bitmapImageRepForCachingDisplay(in: bounds)!
        view.cacheDisplay(in: bounds, to: rep)
        let png = rep.representation(using: .png, properties: [:])!
        let file = outDir.appendingPathComponent("waiting-\(name)-\(dark ? "dark" : "light").png")
        try! png.write(to: file)
        print("wrote \(file.path) height=\(Int(size.height))")
        return png
    }
    @MainActor func menu(_ name: String, _ ids: [String], expect: String?) async -> Data {
        store.selected = Set(ids)
        let headline = store.headline(at: Date())
        print("headline(\(name)): \(headline)")
        if let expect, headline != expect { print("FAIL \(name) headline: \(headline)"); exit(1) }
        let light = await capture(host, name, dark: false, window: panel)
        _ = await capture(host, name, dark: true, window: panel)
        return light
    }
    Task { @MainActor in
        store.projects = all
        let mixed = await menu("mixed", all.map(\.id), expect: "Nope. checkout failed.")
        let one = await menu("one", ["marketing-site"], expect: "Not yet. marketing-site is waiting to deploy.")
        let bare = await menu("no-detail", ["docs"], expect: "Not yet. docs is waiting to deploy.")
        let two = await menu("two", ["marketing-site", "docs"], expect: "Not yet. 2 waiting to deploy.")
        let both = await menu("building-waiting", ["api", "docs"], expect: "Not yet. 1 building, 1 waiting.")

        // One row with its workflows open, at the menu's width.
        let rowHost = NSHostingView(rootView: VStack(spacing: 0) {
            DeployRow(deploy: workflowsDeploy, showTeam: false, showProvider: false, workflowsExpanded: .constant(true))
        }.padding(4).frame(width: 380).environment(store).background(Color(nsColor: .windowBackgroundColor)))
        let rowWindow = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 380, height: 300), styleMask: [.titled], backing: .buffered, defer: false)
        rowWindow.contentView = rowHost
        rowWindow.orderFront(nil)
        let workflows = await capture(rowHost, "workflows", dark: false, window: rowWindow)
        _ = await capture(rowHost, "workflows", dark: true, window: rowWindow)

        // The Notify section at the Settings detail width (see notify-section-capture.py).
        let notifyHost = NSHostingView(rootView: Form { NotifySection(readStatus: { .authorized }) }
            .formStyle(.grouped).environment(store).frame(width: 609, height: 330))
        let notifyWindow = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 609, height: 330), styleMask: [.titled], backing: .buffered, defer: false)
        notifyWindow.contentView = notifyHost
        notifyWindow.orderFront(nil)
        let notify = await capture(notifyHost, "notify", dark: false, window: notifyWindow)
        _ = await capture(notifyHost, "notify", dark: true, window: notifyWindow)

        guard Set([mixed, one, bare, two, both, workflows, notify]).count == 7 else { print("FAIL captures identical across states"); exit(1) }
        print("PASS waiting captures")
        exit(0)
    }
    app.run()
}
'''

out.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory(prefix='deployedyet-waiting-capture-') as tmp:
    files = {'main.swift': main, 'Stubs.swift': stubs, 'Models.swift': models, 'Menu.swift': 'import SwiftUI\n' + menu,
             'Section.swift': 'import SwiftUI\nimport UserNotifications\n' + section}
    for name, text in files.items():
        Path(tmp, name).write_text(text)
    build = subprocess.run([*swiftc, '-o', 'harness', *files], cwd=tmp, capture_output=True, text=True)
    assert build.returncode == 0, build.stderr
    result = subprocess.run(['./harness', str(out)], cwd=tmp, capture_output=True, text=True, timeout=180)
print(result.stdout, end='')
sys.exit(result.returncode)
