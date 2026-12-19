#!/usr/bin/env python3
"""Host the real menu (MenuView, DeployRow, header) with failed GitHub Actions deploys that name the failing job and
step, and capture PNGs in light and dark.

The GitHub deploys are built by the production GitHubClient code (runs + jobs summaries -> Deploy), from synthetic runs
shaped like the real API. Captures: a mixed menu (a multi-workflow GitHub failure, a single-run one with a long job
name, a GitHub failure whose jobs read failed, a Vercel failure, a ready row); the multi-workflow row with its
workflows expanded; and the long-detail row expanded. The Store stub runs the production rows, overall, headline and
buildPhase code from Store.swift; nothing reads user defaults, posts notifications or contacts a provider. Checks the
headline and that captures differ; look at the PNGs to judge layout. Needs a logged-in macOS session.
Output: /private/tmp/deployedyet-github-failure-capture/ (or the folder given as the first argument).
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
out = Path(sys.argv[1] if len(sys.argv) > 1 else '/private/tmp/deployedyet-github-failure-capture')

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
github = (root / 'GitHubClient.swift').read_text().replace('private struct', 'struct').replace('fileprivate static func', 'static func')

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
    let iso = ISO8601DateFormatter()
    let store = Store()
    let account = store.accounts[0]
    func run(_ id: Int, _ name: String, _ conclusion: String, sha: String, minutesAgo: Double, attempt: Int = 1, message: String) -> Run {
        let at = iso.string(from: now.addingTimeInterval(-minutesAgo * 60))
        let json = """
        {"id":\(id),"name":"\(name)","head_branch":"main","head_sha":"\(sha)","event":"push","status":"completed","conclusion":"\(conclusion)",
         "run_attempt":\(attempt),"created_at":"\(at)","run_started_at":"\(at)","updated_at":"\(at)",
         "html_url":"https://github.com/acme/x/actions/runs/\(id)","head_commit":{"message":"\(message)"}}
        """
        return try! JSONDecoder().decode(Run.self, from: Data(json.utf8))
    }
    func jobs(_ json: String) -> String? { try! JSONDecoder().decode(JobsResponse.self, from: Data("{\"jobs\":\(json)}".utf8)).summary }
    // The summaries, from jobs shaped like the real response (vercel/next.js run 49881292399 for the long one).
    let test = jobs(#"[{"name":"build","conclusion":"failure","steps":[{"name":"Set up job","conclusion":"success"},{"name":"Run npm test","conclusion":"failure"}]},{"name":"deploy","conclusion":"skipped","steps":[]}]"#)!
    let lint = jobs(#"[{"name":"eslint","conclusion":"failure","steps":[{"name":"Run npm run lint","conclusion":"failure"}]}]"#)!
    let nextjs = jobs(#"[{"name":"build-next / build","conclusion":"failure","steps":[{"name":"Run ANALYZE=1 pnpm build","conclusion":"failure"}]},{"name":"test devlow package / build","conclusion":"failure","steps":[{"name":"Run ANALYZE=1 pnpm build","conclusion":"failure"}]},{"name":"lint","conclusion":"skipped","steps":[]},{"name":"thank you, next","conclusion":"failure","steps":[{"name":"Run exit 1","conclusion":"failure"}]}]"#)!
    func github(_ name: String, _ runs: [Run], _ failures: [Int: String]) -> Project {
        Repo(stub: "acme/\(name)").project(runs: runs, failures: failures, account: account)
    }
    let api = github("api", [run(1, "CI", "failure", sha: "a1b2c3d4", minutesAgo: 6, message: "Add rate limit headers"),
                            run(2, "Lint", "failure", sha: "a1b2c3d4", minutesAgo: 7, message: "Add rate limit headers"),
                            run(3, "Deploy", "skipped", sha: "a1b2c3d4", minutesAgo: 6, message: "Add rate limit headers")],
                     [1: test, 2: lint])
    let web = github("next-site", [run(4, "build-and-test", "failure", sha: "e5f6a7b8", minutesAgo: 25, attempt: 2, message: "Upgrade to React 20")],
                     [4: nextjs])
    let unread = github("docs", [run(5, "Deploy", "failure", sha: "c9d0e1f2", minutesAgo: 50, message: "Fix search ranking")], [:])
    func other(_ name: String, _ state: DeployState, provider: Provider, minutesAgo: Double, message: String, failure: String? = nil) -> Project {
        var d = Deploy(id: name, provider: provider, projectID: name, projectName: name, accountLabel: "fixture", team: "acme",
                       state: state, isProduction: true, branch: "main", message: message,
                       createdAt: now.addingTimeInterval(-minutesAgo * 60), startedAt: now.addingTimeInterval(-minutesAgo * 60),
                       duration: state == .ready ? 48 : nil, url: nil, siteURL: nil, projectURL: nil, commit: "a1b2c3d4e5f6")
        d.failureDetail = failure
        return Project(id: name, name: name, accountID: account.id, teamID: "acme/\(name)", team: "acme", latest: [d])
    }
    let all = [api, web, unread,
               other("checkout", .failed, provider: .vercel, minutesAgo: 80, message: "Bump stripe-node", failure: "Command \"npm run build\" exited with 1"),
               other("blog", .ready, provider: .cloudflare, minutesAgo: 90, message: "New post")]
    print("api detail: \(api.latest[0].failureDetail ?? "nil")")
    print("next-site detail: \(web.latest[0].failureDetail ?? "nil")")
    print("docs detail: \(unread.latest[0].failureDetail ?? "nil")")
    guard api.latest[0].failureDetail == "CI: build › Run npm test (+1 more workflow)",
          web.latest[0].failureDetail == "build-next / build › Run ANALYZE=1 pnpm build (+2 more)",
          unread.latest[0].state == .failed, unread.latest[0].failureDetail == nil else { print("FAIL details"); exit(1) }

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
        let file = outDir.appendingPathComponent("github-failure-\(name)-\(dark ? "dark" : "light").png")
        try! png.write(to: file)
        print("wrote \(file.path) height=\(Int(size.height))")
        return png
    }
    @MainActor func row(_ deploy: Deploy, _ name: String) async -> Data {
        let rowHost = NSHostingView(rootView: VStack(spacing: 0) {
            DeployRow(deploy: deploy, showTeam: false, showProvider: false, workflowsExpanded: .constant(true))
        }.padding(4).frame(width: 380).environment(store).background(Color(nsColor: .windowBackgroundColor)))
        let rowWindow = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 380, height: 300), styleMask: [.titled], backing: .buffered, defer: false)
        rowWindow.contentView = rowHost
        rowWindow.orderFront(nil)
        let light = await capture(rowHost, name, dark: false, window: rowWindow)
        _ = await capture(rowHost, name, dark: true, window: rowWindow)
        return light
    }
    Task { @MainActor in
        store.projects = all
        store.selected = Set(all.map(\.id))
        let headline = store.headline(at: Date())
        print("headline: \(headline)")
        let mixed = await capture(host, "menu", dark: false, window: panel)
        _ = await capture(host, "menu", dark: true, window: panel)
        let workflows = await row(api.latest[0], "workflows")
        let long = await row(web.latest[0], "long")
        guard Set([mixed, workflows, long]).count == 3 else { print("FAIL captures identical"); exit(1) }
        print("PASS github failure captures")
        exit(0)
    }
    app.run()
}
'''

out.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory(prefix='deployedyet-github-failure-capture-') as tmp:
    files = {'main.swift': main, 'Stubs.swift': stubs, 'Models.swift': models, 'Menu.swift': 'import SwiftUI\n' + menu,
             'GitHub.swift': github}
    for name, text in files.items():
        Path(tmp, name).write_text(text)
    build = subprocess.run([*swiftc, '-o', 'harness', *files], cwd=tmp, capture_output=True, text=True)
    assert build.returncode == 0, build.stderr
    result = subprocess.run(['./harness', str(out)], cwd=tmp, capture_output=True, text=True, timeout=180)
print(result.stdout, end='')
sys.exit(result.returncode)
