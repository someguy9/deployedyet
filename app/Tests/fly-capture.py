#!/usr/bin/env python3
"""Host the real menu (MenuView, DeployRow) with Fly.io releases, and the real Settings Add Account pane (with Fly.io
picked) and account pane for a Fly.io account, and capture PNGs in light and dark.

The Fly.io deploys are built by the production FlyClient code from synthetic GraphQL answers shaped like the real
`organizations -> apps -> releases` response: a release rolling out, one live, one failed with flyctl's error in its
metadata, one interrupted (canceled), next to a GitHub Actions row so the provider logos show. ProviderLogo is the real
view's body drawing each provider's SVG from the asset catalog (the harness has no compiled catalog); ProviderCard,
AddAccountPane and AccountPane are the production views. The Store stub runs the production rows, overall, headline and
buildPhase code from Store.swift; nothing reads user defaults, posts notifications or contacts a provider. Checks the
rows' states and details and that captures differ; look at the PNGs to judge layout. Needs a logged-in macOS session.
Output: /private/tmp/deployedyet-fly-capture/ (or the folder given as the first argument).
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
assets = root.parent / 'Resources/Assets.xcassets'
out = Path(sys.argv[1] if len(sys.argv) > 1 else '/private/tmp/deployedyet-fly-capture')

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
settings_source = (root / 'SettingsView.swift').read_text()
picked = '@State private var provider = Provider.vercel'
add_pane = block(settings_source, 'private struct AddAccountPane').replace('private struct', 'struct', 1)
assert picked in add_pane
add_pane = add_pane.replace(picked, '@State private var provider = Provider.fly') # as if Fly.io's card was clicked
pane = '\n\n'.join([add_pane] + [block(settings_source, s).replace('private struct', 'struct', 1)
                                 for s in ['private struct AccountPane', 'private struct ProjectToggle']])
logo_source = (root / 'ProviderLogo.swift').read_text()
logo_body = block(logo_source, 'struct ProviderLogo')
real_image = 'Image(provider.logo)'
assert real_image in logo_body
logo = logo_body.replace(real_image, 'Image(nsImage: svg(provider.logo))') + '\n\n' + block(logo_source, 'struct ProviderCard')
store_source = (root / 'Store.swift').read_text()
store_methods = '\n'.join(block(store_source, s) for s in [
    'var rows: [Deploy]', 'var recentFetchedRows: [Deploy]', 'func needsFailureAttention(', 'private func tracked(',
    'var overall: DeployState?', 'var headline: String', 'func headline(at now: Date)', 'func typicalBuildTime(', 'func buildPhase(',
])
models = (root / 'Models.swift').read_text()
models = models.replace(block(models, 'func client(token:'), '')
vercel = (root / 'VercelClient.swift').read_text() # FlyClient tidies with VercelClient.tidy
fly = (root / 'FlyClient.swift').read_text()

stubs = r'''
import SwiftUI

@Observable @MainActor final class Store {
    var accounts: [Account] = []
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
    func refresh(full: Bool = false) async {}
    func rename(_ id: UUID, to label: String) {}
    func finishRename(_ id: UUID) {}
    func replaceToken(for account: Account, token: String) async throws {}
    func removeAccount(_ account: Account) {}
    func addAccount(provider: Provider, label: String, token: String) async throws -> Account { Account(label: label, provider: provider) }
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
@MainActor func openAndClose(_ url: URL?) {}
@MainActor func closeMenu() {}

/// The asset catalog's SVG for a logo, as a template image so `foregroundStyle` tints it like the app does.
func svg(_ name: String) -> NSImage {
    let folder = URL(fileURLWithPath: CommandLine.arguments[2]).appendingPathComponent("\(name).imageset")
    let file = try! FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil).first { $0.pathExtension == "svg" }!
    let image = NSImage(contentsOf: file)!
    image.isTemplate = true
    return image
}
'''.replace('STORE_METHODS', store_methods)

main = r'''
import SwiftUI

MainActor.assumeIsolated {
    let app = NSApplication.shared
    app.setActivationPolicy(.accessory)
    let outDir = URL(fileURLWithPath: CommandLine.arguments[1])
    let now = Date()
    let store = Store()
    let account = Account(label: "Acme", provider: .fly)
    let github = Account(label: "octo", provider: .github)
    store.accounts = [account, github]
    let iso = { (minutesAgo: Double) in now.addingTimeInterval(-minutesAgo * 60).formatted(.iso8601) }
    func release(_ id: String, _ version: Int, _ status: String, minutesAgo: Double, took: Double = 0.6, metadata: String = "null") -> String {
        """
        {"id":"\(id)","version":\(version),"status":"\(status)","description":"Release","reason":"","createdAt":"\(iso(minutesAgo))",\
        "updatedAt":"\(iso(minutesAgo - took))","user":{"name":"Ada Lovelace"},"metadata":\(metadata)}
        """
    }
    let failedMeta = #"{"build_info":{"build_id":"b1"},"post_deployment_info":{"flyctl_version":"0.3.200","error":"failed to update machine 3d8d1e7f: timeout reached waiting for health checks to pass for machine 3d8d1e7f: failed to get VM 3d8d1e7f"}}"#
    let answer = """
    {"data":{"organizations":{"nodes":[{"slug":"acme","name":"Acme","type":"SHARED","apps":{"nodes":[
      {"name":"api","hostname":"api.fly.dev","releases":{"nodes":[\(release("r1", 128, "running", minutesAgo: 1.2)),\(release("r0", 127, "complete", minutesAgo: 300))]}},
      {"name":"recorder","hostname":"recorder.fly.dev","releases":{"nodes":[\(release("r2", 50, "complete", minutesAgo: 6, took: 0.45))]}},
      {"name":"worker","hostname":"worker.fly.dev","releases":{"nodes":[\(release("r3", 213, "failed", minutesAgo: 14, metadata: failedMeta))]}},
      {"name":"jobs","hostname":null,"releases":{"nodes":[\(release("r4", 9, "interrupted", minutesAgo: 95))]}}
    ]}}]}}}
    """
    let flyProjects = try! JSONDecoder().decode(FlyResponse.self, from: Data(answer.utf8)).organizations().flatMap { $0.projects(account: account, now: now) }
    let ci = Deploy(id: "gh1", provider: .github, projectID: "octo/site", projectName: "site", accountLabel: "octo", team: "octo",
                    state: .ready, isProduction: true, branch: "main", message: "Ship the new docs",
                    createdAt: now.addingTimeInterval(-40 * 60), startedAt: now.addingTimeInterval(-40 * 60), duration: 62,
                    url: nil, siteURL: nil, projectURL: nil, commit: "a1b2c3d4e5f6")
    let site = Project(id: "octo/site", name: "site", accountID: github.id, teamID: "octo", team: "octo", latest: [ci])
    store.projects = flyProjects + [site]
    store.selected = Set(store.projects.map(\.id))
    for p in flyProjects { print("\(p.name): \(p.latest[0].state.label) \(p.latest[0].shortCommit ?? "") \(p.latest[0].message ?? "") | \(p.latest[0].failureDetail ?? "-")") }
    let states = Dictionary(uniqueKeysWithValues: flyProjects.map { ($0.name, $0.latest[0].state) })
    guard states == ["api": .building, "recorder": .ready, "worker": .failed, "jobs": .canceled],
          flyProjects.first(where: { $0.name == "worker" })?.latest[0].failureDetail?.hasPrefix("failed to update machine 3d8d1e7f") == true
    else { print("FAIL states or detail"); exit(1) }

    @MainActor func capture(_ host: NSView, _ window: NSWindow, _ name: String, dark: Bool) async -> Data {
        window.appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
        try? await Task.sleep(for: .milliseconds(700))
        host.layoutSubtreeIfNeeded()
        let size = host.fittingSize.height > 0 ? host.fittingSize : host.bounds.size
        let bounds = NSRect(x: 0, y: host.bounds.height - size.height, width: size.width, height: size.height)
        let rep = host.bitmapImageRepForCachingDisplay(in: bounds)!
        host.cacheDisplay(in: bounds, to: rep)
        let png = rep.representation(using: .png, properties: [:])!
        let file = outDir.appendingPathComponent("fly-\(name)-\(dark ? "dark" : "light").png")
        try! png.write(to: file)
        print("wrote \(file.path) height=\(Int(size.height))")
        return png
    }
    @MainActor func show(_ view: some View, _ name: String, width: CGFloat, height: CGFloat) async -> Data {
        let host = NSHostingView(rootView: view.environment(store).background(Color(nsColor: .windowBackgroundColor)))
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: width, height: height), styleMask: [.titled], backing: .buffered, defer: false)
        window.contentView = host
        window.orderFront(nil)
        let light = await capture(host, window, name, dark: false)
        _ = await capture(host, window, name, dark: true)
        window.orderOut(nil)
        return light
    }

    Task { @MainActor in
        print("headline: \(store.headline(at: Date()))")
        let menu = await show(MenuView(), "menu", width: 380, height: 700)
        // Settings is 860 wide with a 250 sidebar and a 1pt divider.
        let add = await show(AddAccountPane { _ in }.frame(width: 609, height: 560), "add-account", width: 609, height: 560)
        let pane = await show(AccountPane(account: account) {}.frame(width: 609, height: 420), "account", width: 609, height: 420)
        guard Set([menu, add, pane]).count == 3 else { print("FAIL captures identical"); exit(1) }
        print("PASS fly captures")
        exit(0)
    }
    app.run()
}
'''

out.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory(prefix='deployedyet-fly-capture-') as tmp:
    files = {'main.swift': main, 'Stubs.swift': stubs, 'Models.swift': models, 'Menu.swift': 'import SwiftUI\n' + menu,
             'Settings.swift': 'import SwiftUI\n' + pane, 'Logo.swift': 'import SwiftUI\n' + logo, 'Vercel.swift': vercel, 'Fly.swift': fly}
    for name, text in files.items():
        Path(tmp, name).write_text(text)
    build = subprocess.run([*swiftc, '-o', 'harness', *files], cwd=tmp, capture_output=True, text=True)
    assert build.returncode == 0, build.stderr
    result = subprocess.run(['./harness', str(out), str(assets)], cwd=tmp, capture_output=True, text=True, timeout=180)
print(result.stdout, end='')
print(result.stderr[-2000:], end='', file=sys.stderr)
sys.exit(result.returncode)
