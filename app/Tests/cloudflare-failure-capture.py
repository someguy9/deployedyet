#!/usr/bin/env python3
"""Host the real menu (MenuView, DeployRow, header) with failed Cloudflare builds that say what broke, and capture PNGs
in light and dark.

The deploys are built by the production CloudflareClient code (build and project JSON -> Deploy, build log lines ->
`explained` -> failureDetail) from synthetic data shaped like the real API. Captures: a mixed menu (a wrangler API
failure, an npm ci message that wraps and is cut at 160 characters, a Pages syntax error, the summary
fallback, a terminated build whose log is refused, a live Worker); and the long-detail row alone. The Store stub runs the
production rows, overall, headline and buildPhase code from Store.swift; nothing reads user defaults, posts
notifications or contacts a provider. Checks the details and that captures differ; look at the PNGs to judge layout.
Needs a logged-in macOS session.
Output: /private/tmp/deployedyet-cloudflare-failure-capture/ (or the folder given as the first argument).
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
out = Path(sys.argv[1] if len(sys.argv) > 1 else '/private/tmp/deployedyet-cloudflare-failure-capture')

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
vercel = (root / 'VercelClient.swift').read_text() # the shared line picker
# Its wire types are private; the harness reads them from main.swift.
cloudflare = (root / 'CloudflareClient.swift').read_text().replace('private struct', 'struct')

stubs = r'''
import SwiftUI

@Observable @MainActor final class Store {
    var accounts = [Account(label: "Fixture", provider: .cloudflare)]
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
    let cf = CFAccount(id: "acc", name: "Acme")
    let iso = { (minutesAgo: Double) in now.addingTimeInterval(-minutesAgo * 60).formatted(.iso8601) }
    func decode<T: Decodable>(_ json: String) -> T { try! JSONDecoder().decode(T.self, from: Data(json.utf8)) }
    var logs: [String: [String]] = [:] // no entry: the log can't be read
    func worker(_ name: String, _ outcome: String = "fail", minutesAgo: Double, message: String, branch: String = "main", log: [String]? = nil) -> Project {
        logs["b-\(name)"] = log
        let script: Script = decode("{\"id\":\"\(name)\",\"etag\":\"e\",\"modified_on\":\"\(iso(minutesAgo + 5_000))\"}")
        let build: Build = decode("{\"build_uuid\":\"b-\(name)\",\"status\":\"stopped\",\"build_outcome\":\"\(outcome)\",\"created_on\":\"\(iso(minutesAgo))\",\"running_on\":\"\(iso(minutesAgo))\",\"stopped_on\":\"\(iso(minutesAgo - 0.8))\",\"build_trigger_metadata\":{\"branch\":\"\(branch)\",\"commit_hash\":\"a1b2c3d4e5f6\",\"commit_message\":\"\(message)\",\"deploy_command\":\"npx wrangler \(branch == "main" ? "deploy" : "versions upload")\"}}")
        return script.project(cf: cf, account: account, build: build)
    }
    func pages(_ name: String, minutesAgo: Double, message: String, log: [String]) -> Project {
        logs["d-\(name)"] = log
        let project: PagesProject = decode("{\"id\":\"\(name)\",\"name\":\"\(name)\",\"latest_deployment\":{\"id\":\"d-\(name)\",\"environment\":\"production\",\"created_on\":\"\(iso(minutesAgo))\",\"latest_stage\":{\"name\":\"build\",\"status\":\"failure\"},\"deployment_trigger\":{\"metadata\":{\"branch\":\"main\",\"commit_hash\":\"b2c3d4e5f6a1\",\"commit_message\":\"\(message)\"}}}}")
        return project.project(cf: cf, account: account)
    }
    let api = worker("api-gateway", minutesAgo: 4, message: "Queue webhooks", log: [
        "Executing user deploy command: npx wrangler deploy", "",
        "✘ [ERROR] A request to the Cloudflare API (/accounts/0123456789abcdef0123456789abcdef/workers/scripts/api-gateway/deployments) failed.", "",
        "  The uploaded script has no registered event handlers. [code: 10068]", "Failed: error occurred while running deploy command"])
    let npm = worker("dashboard", minutesAgo: 18, message: "Bump chart library", branch: "feat/usage", log: [
        "Installing project dependencies: npm clean-install --progress=false", "npm error code EUSAGE", "npm error",
        "npm error `npm ci` can only install packages when your package.json and package-lock.json or npm-shrinkwrap.json are in sync. Please update your lock file with `npm install` before continuing.",
        "npm error", "npm error Usage:", "Failed: error occurred while installing tools or dependencies"])
    let docs = pages("docs", minutesAgo: 40, message: "Document the API", log: [
        "Executing user command: npx @cloudflare/next-on-pages@1", "▲  Failed to compile.", "▲  ./src/app/docs/page.tsx", "▲  Error: ",
        "▲   \u{1B}[31mx\u{1B}[0m Unexpected token `main`. Expected jsx identifier", "▲  Error: Command \"npm run build\" exited with 1", "Failed: error occurred while running build command"])
    let summary = worker("landing", minutesAgo: 65, message: "New hero", log: ["Executing user deploy command: npx wrangler deploy", "✘ [ERROR] ", "Failed: error occurred while running deploy command"])
    let terminated = worker("image-resizer", "terminated", minutesAgo: 90, message: "Support AVIF")
    let ready = worker("blog", "success", minutesAgo: 120, message: "New post")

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
        let file = outDir.appendingPathComponent("cloudflare-failure-\(name)-\(dark ? "dark" : "light").png")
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
        let read = logs
        let log = { (deploy: Deploy) throws -> [String] in
            guard let log = read[deploy.id] else { throw AppError.http(403, .cloudflare) }
            return log
        }
        // Two accounts' worth: only the newest 3 failures per account are read.
        var all = await CloudflareClient.explained([api, npm, docs], now: now, log: log)
        all += await CloudflareClient.explained([summary, terminated, ready], now: now, log: log)
        let details = all.map { $0.latest[0].failureDetail }
        for p in all { print("\(p.name): \(p.latest[0].failureDetail ?? "nil")") }
        guard details[0] == "The uploaded script has no registered event handlers. [code: 10068]",
              details[1]?.count == 160, details[1]?.hasSuffix("…") == true,
              details[2] == "Unexpected token `main`. Expected jsx identifier",
              details[3] == "Deploy command failed", details[4] == "Build terminated", details[5] == nil else { print("FAIL details"); exit(1) }
        store.projects = all
        store.selected = Set(all.map(\.id))
        print("headline: \(store.headline(at: Date()))")
        let mixed = await capture(host, "menu", dark: false, window: panel)
        _ = await capture(host, "menu", dark: true, window: panel)
        let long = await row(all[1].latest[0], "long")
        guard mixed != long else { print("FAIL captures identical"); exit(1) }
        print("PASS cloudflare failure captures")
        exit(0)
    }
    app.run()
}
'''

out.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory(prefix='deployedyet-cloudflare-failure-capture-') as tmp:
    files = {'main.swift': main, 'Stubs.swift': stubs, 'Models.swift': models, 'Menu.swift': 'import SwiftUI\n' + menu,
             'Vercel.swift': vercel, 'Cloudflare.swift': cloudflare}
    for name, text in files.items():
        Path(tmp, name).write_text(text)
    build = subprocess.run([*swiftc, '-o', 'harness', *files], cwd=tmp, capture_output=True, text=True)
    assert build.returncode == 0, build.stderr
    result = subprocess.run(['./harness', str(out)], cwd=tmp, capture_output=True, text=True, timeout=180)
print(result.stdout, end='')
sys.exit(result.returncode)
