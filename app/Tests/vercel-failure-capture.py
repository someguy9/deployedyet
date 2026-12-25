#!/usr/bin/env python3
"""Host the real menu (MenuView, DeployRow, header) with failed Vercel deploys that say what broke, and capture PNGs
in light and dark.

The Vercel deploys are built by the production VercelClient code (build log lines -> firstErrorLine -> Deploy), from
synthetic logs and deployments shaped like the real API. Captures: a mixed menu (an Astro error line, a Next.js type
error, a long tsc line that wraps and is cut at 160 characters, an errorMessage fallback, an alias failure, a ready
row); and the long-detail row alone. The Store stub runs the production rows, overall, headline and buildPhase code
from Store.swift; nothing reads user defaults, posts notifications or contacts a provider. Checks the details and that
captures differ; look at the PNGs to judge layout. Needs a logged-in macOS session.
Output: /private/tmp/deployedyet-vercel-failure-capture/ (or the folder given as the first argument).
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
out = Path(sys.argv[1] if len(sys.argv) > 1 else '/private/tmp/deployedyet-vercel-failure-capture')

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
# Its wire types are private; the harness reads them from main.swift.
vercel = (root / 'VercelClient.swift').read_text().replace('private struct', 'struct').replace('fileprivate static func', 'static func')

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
    var notifyFailed = true
    var notifyReady = true
    var notifyApproval = true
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
    let account = store.accounts[0]
    let esc = "\u{1B}"
    let team = try! JSONDecoder().decode(Team.self, from: Data(#"{"id":"team_acme","slug":"acme","name":"Acme"}"#.utf8))
    // Each failed deploy's detail comes from the production picker over a log shaped like the real events response.
    func vercel(_ name: String, state: String = "ERROR", minutesAgo: Double, message: String, branch: String = "main",
                log: [String] = [], errorMessage: String? = nil, alias: String? = nil) -> Project {
        let created = (now.timeIntervalSince1970 - minutesAgo * 60) * 1000
        let a = alias.map { ",\"aliasError\":{\"message\":\"\($0)\",\"code\":\"DOMAIN_VERIFICATION_FAILED\"}" } ?? ""
        let json = "{\"id\":\"prj_\(name)\",\"name\":\"\(name)\",\"latestDeployments\":[{\"id\":\"dpl_\(name)\",\"createdAt\":\(created),\"buildingAt\":\(created),\"readyAt\":\(created + 48_000),\"readyState\":\"\(state)\",\"target\":\"\(branch == "main" ? "production" : "preview")\"\(a),\"meta\":{\"githubCommitMessage\":\"\(message)\",\"githubCommitRef\":\"\(branch)\",\"githubCommitSha\":\"a1b2c3d4e5f6\"}}]}"
        let p = try! JSONDecoder().decode(VProject.self, from: Data(json.utf8))
        let detail = VercelClient.firstErrorLine(log) ?? errorMessage.map { VercelClient.tidy($0) }
        return p.project(team: team, account: account, failures: detail.map { ["dpl_\(name)": $0] } ?? [:])
    }
    let astro = vercel("marketing-site", minutesAgo: 4, message: "Add pricing FAQ", log: [
        "> astro check && astro build",
        "\(esc)[96msrc/pages/pricing.astro\(esc)[0m:\(esc)[93m12\(esc)[0m:\(esc)[93m40\(esc)[0m - \(esc)[91merror\(esc)[0m\(esc)[90m astro: \(esc)[0mexpected `,` but instead found `plans`",
        "Result (18 files): ", "- 2 errors", "Error: [BUILD_UTILS_SPAWN_1] Command \"npm run build\" exited with 1"])
    let next = vercel("dashboard", minutesAgo: 18, message: "Show usage chart", branch: "feat/usage", log: [
        "Failed to compile.", "", "./app/usage/page.tsx:5:7", "Type error: Type 'string' is not assignable to type 'number'.",
        "Next.js build worker exited with code: 1 and signal: null", "Error: Command \"npm run build\" exited with 1"])
    let longLine = "src/server/billing/" + "invoices/" + "reconcile.ts(42,17): error TS2345: Argument of type 'Invoice | undefined' is not assignable to parameter of type 'Invoice'. Type 'undefined' is not assignable to type 'Invoice'."
    let tsc = vercel("api-gateway", minutesAgo: 40, message: "Reconcile invoices nightly", log: ["> tsc -p .", longLine, "Found 1 error.", "Error: Command \"npm run build\" exited with 2"])
    let fallback = vercel("docs", minutesAgo: 65, message: "Bump astro", log: ["npm ERR! code ELIFECYCLE", "Error: Command \"npm run build\" exited with 1"],
                          errorMessage: "Command \"npm run build\" exited with 1")
    let alias = vercel("landing", minutesAgo: 90, message: "New hero", alias: "The domain example.dev could not be verified")
    let ready = vercel("blog", state: "READY", minutesAgo: 120, message: "New post")
    let all = [astro, next, tsc, fallback, alias, ready]
    for p in all { print("\(p.name): \(p.latest[0].failureDetail ?? "nil")") }
    guard astro.latest[0].failureDetail == "src/pages/pricing.astro:12:40 - error astro: expected `,` but instead found `plans`",
          next.latest[0].failureDetail == "Type error: Type 'string' is not assignable to type 'number'.",
          tsc.latest[0].failureDetail?.count == 160, tsc.latest[0].failureDetail?.hasSuffix("…") == true,
          fallback.latest[0].failureDetail == "Command \"npm run build\" exited with 1",
          alias.latest[0].failureDetail == "The domain example.dev could not be verified (DOMAIN_VERIFICATION_FAILED)",
          ready.latest[0].failureDetail == nil else { print("FAIL details"); exit(1) }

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
        let file = outDir.appendingPathComponent("vercel-failure-\(name)-\(dark ? "dark" : "light").png")
        try! png.write(to: file)
        print("wrote \(file.path) height=\(Int(size.height))")
        return png
    }
    @MainActor func row(_ deploy: Deploy, _ name: String) async -> Data {
        let rowHost = NSHostingView(rootView: VStack(spacing: 0) {
            DeployRow(deploy: deploy, showTeam: false, showProvider: false, workflowsExpanded: .constant(false))
        }.padding(4).frame(width: 380).environment(store).background(Color(nsColor: .windowBackgroundColor)))
        let rowWindow = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 380, height: 200), styleMask: [.titled], backing: .buffered, defer: false)
        rowWindow.contentView = rowHost
        rowWindow.orderFront(nil)
        let light = await capture(rowHost, name, dark: false, window: rowWindow)
        _ = await capture(rowHost, name, dark: true, window: rowWindow)
        return light
    }
    Task { @MainActor in
        store.projects = all
        store.selected = Set(all.map(\.id))
        print("headline: \(store.headline(at: Date()))")
        let mixed = await capture(host, "menu", dark: false, window: panel)
        _ = await capture(host, "menu", dark: true, window: panel)
        let long = await row(tsc.latest[0], "long")
        guard mixed != long else { print("FAIL captures identical"); exit(1) }
        print("PASS vercel failure captures")
        exit(0)
    }
    app.run()
}
'''

out.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory(prefix='deployedyet-vercel-failure-capture-') as tmp:
    files = {'main.swift': main, 'Stubs.swift': stubs, 'Models.swift': models, 'Menu.swift': 'import SwiftUI\n' + menu,
             'Vercel.swift': vercel}
    for name, text in files.items():
        Path(tmp, name).write_text(text)
    build = subprocess.run([*swiftc, '-o', 'harness', *files], cwd=tmp, capture_output=True, text=True)
    assert build.returncode == 0, build.stderr
    result = subprocess.run(['./harness', str(out)], cwd=tmp, capture_output=True, text=True, timeout=180)
print(result.stdout, end='')
sys.exit(result.returncode)
