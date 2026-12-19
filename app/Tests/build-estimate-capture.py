#!/usr/bin/env python3
"""Host the real menu (MenuView, DeployRow, header) with building deploys in every estimate state and capture PNGs.

Rows: no estimate, ~40s left, ~2m left, almost done, overdue (usually 2m) and a long preview name, plus the header
with one building deploy (about 40s left, and usually takes 2m). Light and dark at the menu's 380pt width.
The Store stub runs the production rows, headline and typicalBuildTime code from Store.swift on synthetic samples;
nothing reads user defaults or contacts a provider. Checks the drawn text fits on one line (row heights) and the
captures differ between states; look at the PNGs to judge layout. Needs a logged-in macOS session.
Output: /private/tmp/deployedyet-estimate-capture/ (or the folder given as the first argument).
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
out = Path(sys.argv[1] if len(sys.argv) > 1 else '/private/tmp/deployedyet-estimate-capture')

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
    var accounts = [Account(label: "Fixture", provider: .vercel)]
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

MainActor.assumeIsolated {
    let app = NSApplication.shared
    app.setActivationPolicy(.accessory)
    let outDir = URL(fileURLWithPath: CommandLine.arguments[1])
    let now = Date()
    let store = Store()
    // Building deploys: created a while ago (the visible timer includes the queue), started `startedAgo` seconds ago.
    @MainActor func building(_ name: String, minutesAgo: Double, startedAgo: Double, typical: TimeInterval?, production: Bool = true, provider: Provider = .vercel) -> Project {
        let d = Deploy(id: name, provider: provider, projectID: name, projectName: name, accountLabel: "fixture", team: "team",
                       state: .building, isProduction: production, branch: production ? "main" : "feature/pricing-table", message: "Update pricing copy",
                       createdAt: now.addingTimeInterval(-minutesAgo * 60), startedAt: now.addingTimeInterval(-startedAgo),
                       duration: nil, url: nil, siteURL: nil, projectURL: nil, commit: "a1b2c3d4e5f6")
        if let typical {
            store.buildSamples[name] = (0..<5).map { BuildEstimate.Sample(id: "\(name)-\($0)", createdAt: now.addingTimeInterval(-Double($0 + 1) * 3600), duration: typical) }
        }
        return Project(id: name, name: name, accountID: store.accounts[0].id, teamID: "team", team: "team", latest: [d])
    }
    let all = [
        building("no-history", minutesAgo: 1.4, startedAgo: 80, typical: nil),
        building("marketing", minutesAgo: 1.5, startedAgo: 18, typical: 60),
        building("docs", minutesAgo: 1, startedAgo: 40, typical: 180, provider: .cloudflare),
        building("checkout", minutesAgo: 2, startedAgo: 115, typical: 120),
        building("api", minutesAgo: 4.2, startedAgo: 240, typical: 120, provider: .github),
        building("customer-dashboard-internal-admin-tools", minutesAgo: 12.4, startedAgo: 20, typical: 150, production: false),
    ]

    let host = NSHostingView(rootView: MenuView().environment(store).background(Color(nsColor: .windowBackgroundColor)))
    let panel = NSPanel(contentRect: NSRect(x: 200, y: 200, width: 380, height: 900), styleMask: [.titled], backing: .buffered, defer: false)
    panel.contentView = host
    panel.orderFront(nil)

    @MainActor func capture(_ name: String, dark: Bool) async -> Data {
        panel.appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
        try? await Task.sleep(for: .milliseconds(600))
        host.layoutSubtreeIfNeeded()
        let size = host.fittingSize
        let bounds = NSRect(x: 0, y: host.bounds.height - size.height, width: size.width, height: size.height)
        let rep = host.bitmapImageRepForCachingDisplay(in: bounds)!
        host.cacheDisplay(in: bounds, to: rep)
        let png = rep.representation(using: .png, properties: [:])!
        let file = outDir.appendingPathComponent("estimate-\(name)-\(dark ? "dark" : "light").png")
        try! png.write(to: file)
        print("wrote \(file.path) height=\(Int(size.height))")
        return png
    }
    Task { @MainActor in
        store.projects = all
        store.selected = Set(all.map(\.id))
        print("headline(all): \(store.headline(at: Date()))")
        for d in store.rows {
            let phase = BuildEstimate.phase(d, typical: store.typicalBuildTime(d.projectID), at: Date())
            print("row \(d.projectName): \(phase.map(BuildEstimate.rowText) ?? "(no estimate)")")
        }
        let allLight = await capture("rows", dark: false)
        _ = await capture("rows", dark: true)
        let rowsHeight = host.fittingSize.height
        store.selected = ["marketing"]
        print("headline(one): \(store.headline(at: Date()))")
        let oneLight = await capture("one", dark: false)
        _ = await capture("one", dark: true)
        let oneHeight = host.fittingSize.height
        store.selected = ["api"]
        print("headline(overdue): \(store.headline(at: Date()))")
        let overdueLight = await capture("one-overdue", dark: false)
        _ = await capture("one-overdue", dark: true)
        store.selected = ["no-history"]
        print("headline(no estimate): \(store.headline(at: Date()))")
        let plainLight = await capture("one-none", dark: false)
        let plainHeight = host.fittingSize.height
        print("heights rows=\(Int(rowsHeight)) one=\(Int(oneHeight)) none=\(Int(plainHeight))")
        guard oneHeight == plainHeight else { print("FAIL the estimate made the one-row menu taller (wrapped)"); exit(1) }
        // Header, filters, footer and 5 short rows + 1 long one, each one line of name: no row wrapped if it fits this.
        guard rowsHeight - oneHeight < 6 * 62 else { print("FAIL rows look wrapped: \(rowsHeight) vs \(oneHeight)"); exit(1) }
        guard Set([allLight, oneLight, overdueLight, plainLight]).count == 4 else { print("FAIL captures identical across states"); exit(1) }
        print("PASS estimate captures")
        exit(0)
    }
    app.run()
}
'''

out.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory(prefix='deployedyet-estimate-capture-') as tmp:
    files = {'main.swift': main, 'Stubs.swift': stubs, 'Models.swift': models, 'Menu.swift': 'import SwiftUI\n' + menu}
    for name, text in files.items():
        Path(tmp, name).write_text(text)
    build = subprocess.run([*swiftc, '-o', 'harness', *files], cwd=tmp, capture_output=True, text=True)
    assert build.returncode == 0, build.stderr
    result = subprocess.run(['./harness', str(out)], cwd=tmp, capture_output=True, text=True, timeout=120)
print(result.stdout, end='')
sys.exit(result.returncode)
