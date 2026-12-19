#!/usr/bin/env python3
"""Drive the real menu (MenuView + DeployRow) with synthesized key events and check keyboard navigation.

Hosts the production views in an NSPanel (the menu's key monitor only acts on its own window), posts keyDown events
through NSApp.postEvent so local monitors see them, and checks what the stubbed opener received.
The menu's monitor registration is routed through a wrapper that records which keys its handler passed on
(local monitors run in no fixed order, so a second monitor can't tell).
Not covered: VoiceOver (SwiftUI builds no accessibility tree without an assistive client attached).
Also writes light and dark PNGs with a selected row. Needs a logged-in macOS session (it opens a window for a moment).
Synthetic deploys and a stubbed Store and opener: nothing reads user defaults or opens a browser.
Output: /private/tmp/deployedyet-menu-keyboard-proof/ (or the folder given as the first argument).
DEPLOYEDYET_SOURCES points at another Sources folder, e.g. main's, to show the checks fail there.
"""
from pathlib import Path
import os
import subprocess
import sys
import tempfile

# Some Xcode installs leave SwiftUI's macro plugins (@State) off swiftc's default search path.
plugins = Path(subprocess.run(['xcode-select', '-p'], capture_output=True, text=True).stdout.strip(),
               'Platforms/MacOSX.platform/Developer/usr/lib/swift/host/plugins')
swiftc = ['swiftc', *(['-plugin-path', str(plugins)] if plugins.is_dir() else [])]
root = Path(os.environ.get('DEPLOYEDYET_SOURCES') or Path(__file__).resolve().parents[2] / 'app/Sources')
out = Path(sys.argv[1] if len(sys.argv) > 1 else '/private/tmp/deployedyet-menu-keyboard-proof')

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
starts = ['struct MenuView', 'struct StatusIcon', 'struct StatusBadge', 'struct DeployRow', 'extension Date {']
for optional in ['@MainActor func openDeploy', 'struct WindowReader']:
    if optional in menu_source:
        starts.append(optional)
menu = '\n\n'.join(block(menu_source, s) for s in starts)
# Only the registration call changes; the handler is the production one.
menu = menu.replace('NSEvent.addLocalMonitorForEvents(', 'HarnessMonitor.add(')
models = (root / 'Models.swift').read_text()
models = models.replace(block(models, 'func client(token:'), '')

stubs = r'''
import SwiftUI

@Observable @MainActor final class Store {
    var accounts = [Account(label: "Fixture", provider: .github)]
    var projects: [Project] = []
    var rows: [Deploy] = []
    var recentFetchedRows: [Deploy] { rows }
    var monitoringDegraded = false
    var lastSuccessfulChecks: [UUID: Date] = [:]
    var errors: [UUID: String] = [:]
    var backoff: [UUID: Date] = [:]
    var refreshing = false
    var overall: DeployState? = .failed
    var headline = "Failed. 1 deploy failed."
    func headline(at now: Date) -> String { headline }
    func typicalBuildTime(_ projectID: String) -> TimeInterval? { nil }
    func buildPhase(_ deploy: Deploy, at now: Date) -> BuildEstimate.Phase? { nil }
    var watched: Set<String> = []
    var trackPreviews = false
    var productionOnly: Set<String> = []
    var menuOpen = true
    func refreshNow() async {}
    func needsFailureAttention(_ d: Deploy) -> Bool { d.state == .failed }
    func isAcknowledged(_ d: Deploy) -> Bool { false }
    func toggleWatch(_ id: String) {}
    func toggleProductionOnly(_ id: String) {}
    func toggleFailureAcknowledgement(_ d: Deploy) {}
    func untrack(_ id: String) {}
}

final class Analytics {
    enum Event { case deploymentOpened }
    static let shared = Analytics()
    var captured = 0
    func capture(_ event: Event) { captured += 1 }
}

@MainActor enum SettingsWindow { static func show(_ store: Store, account: UUID? = nil) {} }

/// The real logo reads the app's asset catalog; a tinted dot keeps the meta line's shape.
struct ProviderLogo: View {
    let provider: Provider
    var size: CGFloat = 16
    var body: some View { Circle().fill(provider.tint).frame(width: size, height: size) }
}

/// Stands in for the real opener after its https guard: records instead of opening a browser.
@MainActor var opened: [URL] = []
@MainActor func openAndClose(_ url: URL?) {
    guard let url, url.scheme == "https" else { return }
    opened.append(url)
}
@MainActor func closeMenu() {}

/// Keys the menu let through: each posted key starts here and is removed when the menu's handler consumes it.
@MainActor var passed: [UInt16] = []
enum HarnessMonitor {
    static func add(matching mask: NSEvent.EventTypeMask, handler: @escaping (NSEvent) -> NSEvent?) -> Any? {
        NSEvent.addLocalMonitorForEvents(matching: mask) { event in
            let result = handler(event)
            if result == nil { MainActor.assumeIsolated { passed.removeAll { $0 == event.keyCode } } }
            return result
        }
    }
}
'''

main = r'''
import SwiftUI

func fail(_ message: String) -> Never { print("FAIL \(message)"); exit(1) }

MainActor.assumeIsolated {
    let app = NSApplication.shared
    app.setActivationPolicy(.accessory)
    let outDir = URL(fileURLWithPath: CommandLine.arguments[1])
    let now = Date()
    func deploy(_ id: String, _ provider: Provider, _ state: DeployState, minutesAgo: Double, message: String,
                detail: String? = nil, workflows: [DeployWorkflow]? = nil, project: String? = nil, site: Bool = true) -> Deploy {
        var d = Deploy(id: id, provider: provider, projectID: project ?? id, projectName: project ?? id, accountLabel: "fixture", team: "team",
                       state: state, isProduction: true, branch: "main", message: message,
                       createdAt: now.addingTimeInterval(-minutesAgo * 60), startedAt: now.addingTimeInterval(-minutesAgo * 60),
                       duration: state == .building ? nil : 52, url: URL(string: "https://example.com/deploy/\(id)"),
                       siteURL: site ? URL(string: "https://\(id).example.com") : nil, projectURL: nil, commit: "a1b2c3d4e5f6")
        d.failureDetail = detail
        d.workflows = workflows
        return d
    }
    let failed = deploy("checkout", .vercel, .failed, minutesAgo: 12, message: "Bump dependencies",
                        detail: "npm ERR! missing script: build")
    let building = deploy("marketing", .cloudflare, .building, minutesAgo: 1, message: "Update pricing copy")
    let github = deploy("api", .github, .ready, minutesAgo: 30, message: "Add rate limits", workflows: [
        DeployWorkflow(id: 1, name: "CI", state: .ready, detail: "1m 12s", attempt: 1, url: URL(string: "https://example.com/run/1")),
        DeployWorkflow(id: 2, name: "Deploy", state: .ready, detail: "2m 3s", attempt: 1, url: URL(string: "https://example.com/run/2")),
    ])
    let older = deploy("docs", .vercel, .ready, minutesAgo: 60 * 24 * 10, message: "Fix typo")
    // Display order: Failed [checkout], In progress [marketing], Today [api], Earlier [docs].
    let store = Store()
    store.rows = [older, github, building, failed]
    store.projects = store.rows.map { Project(id: $0.id, name: $0.projectName, accountID: store.accounts[0].id, teamID: "team", team: "team", latest: [$0]) }

    var filter = DeployFilter()
    filter.query = "npm err"
    guard store.rows.filter(filter.matches).map(\.id) == ["checkout"] else { fail("search by failure detail finds the failed row") }
    print("PASS search by failure detail finds the failed row")

    // cacheDisplay skips the window background, so paint it in for the captures.
    let host = NSHostingView(rootView: MenuView().environment(store).background(Color(nsColor: .windowBackgroundColor)))
    let panel = NSPanel(contentRect: NSRect(x: 200, y: 200, width: 380, height: 760), styleMask: [.titled], backing: .buffered, defer: false)
    panel.contentView = host

    @MainActor func key(_ code: UInt16, _ chars: String, _ mods: NSEvent.ModifierFlags = [], in window: NSWindow? = nil) async {
        let event = NSEvent.keyEvent(with: .keyDown, location: .zero, modifierFlags: mods, timestamp: ProcessInfo.processInfo.systemUptime,
                                     windowNumber: (window ?? panel).windowNumber, context: nil, characters: chars,
                                     charactersIgnoringModifiers: chars, isARepeat: false, keyCode: code)!
        passed = [code]
        app.postEvent(event, atStart: false)
        try? await Task.sleep(for: .milliseconds(150))
    }
    let down = { await key(125, "\u{F701}") }, up = { await key(126, "\u{F700}") }
    let left = { await key(123, "\u{F702}") }, right = { await key(124, "\u{F703}") }
    let enter = { await key(36, "\r") }
    @MainActor func check(_ ok: Bool, _ label: String) { if !ok { fail(label) }; print("PASS \(label)") }
    @MainActor func lastOpened() -> String { opened.last?.absoluteString ?? "nothing" }
    @MainActor func expectOpen(_ url: URL?, _ label: String) async {
        let before = opened.count
        await enter()
        check(opened.count == before + 1 && opened.last == url, "\(label) (opened \(lastOpened()))")
    }
    @MainActor func textField(in view: NSView) -> NSTextField? {
        if let field = view as? NSTextField, field.isEditable { return field }
        return view.subviews.lazy.compactMap { textField(in: $0) }.first
    }
    @MainActor func capture(_ name: String, dark: Bool) async -> Data {
        panel.appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
        try? await Task.sleep(for: .milliseconds(400))
        host.layoutSubtreeIfNeeded()
        let size = host.fittingSize
        let bounds = NSRect(x: 0, y: host.bounds.height - size.height, width: size.width, height: size.height)
        let rep = host.bitmapImageRepForCachingDisplay(in: bounds)!
        host.cacheDisplay(in: bounds, to: rep)
        let png = rep.representation(using: .png, properties: [:])!
        let file = outDir.appendingPathComponent("menu-\(name)-\(dark ? "dark" : "light").png")
        try! png.write(to: file)
        print("wrote \(file.path)")
        return png
    }
    Task { @MainActor in
        app.activate(ignoringOtherApps: true)
        panel.makeKeyAndOrderFront(nil)
        try? await Task.sleep(for: .seconds(1))
        guard let field = textField(in: host) else { fail("found the search field") }
        panel.makeFirstResponder(field)
        try? await Task.sleep(for: .milliseconds(200))
        let fieldEditor = panel.firstResponder as? NSTextView
        check(fieldEditor != nil, "search field has focus (first responder is its field editor)")
        print("panel is key: \(panel.isKeyWindow)")

        await enter()
        check(opened.isEmpty && passed == [36], "Return with no selection does nothing and reaches the field")
        await up()
        check(passed == [126], "↑ with no selection reaches the field")

        await down()
        check(passed.isEmpty, "↓ is not passed to the focused search field (passed \(passed))")
        await expectOpen(failed.url, "↓ selects the first row, Return opens it")
        await down(); await down()
        await expectOpen(github.url, "↓↓ moves down two rows across sections")
        await up()
        await expectOpen(building.url, "↑ moves back one row")
        await up(); await up(); await up()
        await expectOpen(failed.url, "↑ on the first row stays put")
        check(Analytics.shared.captured == opened.count, "keyboard opens go through the analytics capture")

        await down(); await down() // api, the row with workflows
        let collapsed = host.fittingSize.height
        await right()
        let expanded = host.fittingSize.height
        check(expanded > collapsed + 20, "→ expands the selected row's workflows (\(collapsed) → \(expanded) pt)")
        await left()
        check(host.fittingSize.height == collapsed, "← collapses them again")
        await key(36, "\r", .option)
        check(opened.last == github.siteURL, "⌥Return opens the site (opened \(lastOpened()))")
        await key(125, "\u{F701}", .command)
        check(passed == [125], "⌘↓ is left alone")
        await key(53, "\u{1b}")
        check(passed == [53], "Escape is left alone")
        // Open panels and alert sheets are NSPanels too: keys there must not drive the menu.
        let other = NSPanel(contentRect: NSRect(x: 0, y: 0, width: 200, height: 100), styleMask: [.titled], backing: .buffered, defer: false)
        other.orderFront(nil)
        await key(125, "\u{F701}", in: other)
        check(passed == [125], "↓ in another panel is left alone")
        await key(36, "\r", in: other)
        check(passed == [36] && opened.last == github.siteURL, "Return in another panel opens nothing")
        other.orderOut(nil)

        let selectedLight = await capture("selected", dark: false)
        _ = await capture("selected", dark: true)
        panel.appearance = NSAppearance(named: .aqua)
        store.menuOpen = false
        try? await Task.sleep(for: .milliseconds(300))
        store.menuOpen = true
        let noneLight = await capture("unselected", dark: false)
        check(selectedLight != noneLight, "the selected row draws a highlight; closing the menu clears it")
        await enter()
        check(passed == [36], "no selection after the menu closes")

        // Select the last row, then narrow the list by typing: the selection clamps onto what is left.
        for _ in 0..<4 { await down() }
        await expectOpen(older.url, "↓ reaches the last row")
        for (code, ch) in [(45, "n"), (35, "p"), (46, "m")] as [(UInt16, String)] { await key(code, ch) }
        if field.stringValue != "npm" { // posted typing needs a key window; type into the field editor directly otherwise
            print("typing via the field editor (posted characters did not reach the field)")
            fieldEditor?.selectAll(nil)
            fieldEditor?.insertText("npm", replacementRange: NSRange(location: NSNotFound, length: 0))
            try? await Task.sleep(for: .milliseconds(300))
        }
        check(field.stringValue == "npm", "query typed into the search field")
        await expectOpen(failed.url, "selection clamps to the only row matching the failure detail")
        await left()
        check(passed == [123], "← with a row selected but no workflows reaches the field (cursor movement)")

        @MainActor func type(_ text: String) async {
            fieldEditor?.selectAll(nil)
            fieldEditor?.insertText(text, replacementRange: NSRange(location: NSNotFound, length: 0))
            try? await Task.sleep(for: .milliseconds(300))
        }
        // A GitHub row selected while there's a query: ←/→ edit the query, they don't fold workflows.
        await type("api")
        await expectOpen(github.url, "selection lands on the GitHub row")
        let before = host.fittingSize.height
        await left(); await right()
        check(passed == [124] && host.fittingSize.height == before, "←/→ with a query move the caret, not the workflows")

        // An input method composing in the search field keeps ↓ and Return.
        fieldEditor?.setMarkedText("に", selectedRange: NSRange(location: 1, length: 0), replacementRange: NSRange(location: NSNotFound, length: 0))
        let openedBefore = opened.count
        await down()
        check(passed == [125], "↓ while composing goes to the input method")
        await enter()
        check(passed == [36] && opened.count == openedBefore, "Return while composing commits text, opens nothing")
        fieldEditor?.unmarkText()

        // A refresh replaces the selected deploy with a newer one for the same project: the selection follows it.
        await type("")
        store.menuOpen = false; try? await Task.sleep(for: .milliseconds(200)); store.menuOpen = true
        for _ in 0..<3 { await down() } // checkout, marketing, api
        await expectOpen(github.url, "↓↓↓ from a fresh open selects the GitHub row")
        let rebuilt = deploy("api-2", .github, .building, minutesAgo: 0.5, message: "Retry", project: "api", site: false)
        store.rows = [older, github, building, failed].map { $0.id == "api" ? rebuilt : $0 }
        try? await Task.sleep(for: .milliseconds(300))
        await expectOpen(rebuilt.url, "selection follows the project when a refresh replaces its deploy")
        await key(36, "\r", .option)
        check(passed == [36], "⌥Return on a row without a site is left alone")

        fieldEditor?.selectAll(nil)
        fieldEditor?.insertText("nothing-matches", replacementRange: NSRange(location: NSNotFound, length: 0))
        try? await Task.sleep(for: .milliseconds(300))
        await enter()
        check(passed == [36], "selection clears when no rows match")
        await down()
        check(passed == [125], "↓ with no rows reaches the field")
        print("PASS menu keyboard navigation")
        exit(0)
    }
    app.run()
}
'''

out.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory(prefix='deployedyet-menu-keyboard-') as tmp:
    files = {'main.swift': main, 'Stubs.swift': stubs, 'Models.swift': models, 'Menu.swift': 'import SwiftUI\n' + menu}
    for name, text in files.items():
        Path(tmp, name).write_text(text)
    build = subprocess.run([*swiftc, '-o', 'harness', *files], cwd=tmp, capture_output=True, text=True)
    assert build.returncode == 0, build.stderr
    result = subprocess.run(['./harness', str(out)], cwd=tmp, capture_output=True, text=True, timeout=120)
print(result.stdout, end='')
sys.exit(result.returncode)
