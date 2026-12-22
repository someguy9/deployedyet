#!/usr/bin/env python3
"""Host the real "Notify me when" section and capture it as PNGs for each notification permission state.

Writes light and dark captures for denied, not determined and authorized at the Settings detail width, and checks
that the denied and not-determined captures differ from the authorized one (look at the PNGs to judge layout). Needs a logged-in macOS session (it opens a window for a moment).
Stubbed Store and injected permission, never real user defaults or the real notification center.
Output: /private/tmp/deployedyet-notify-proof/ (or the folder given as the first argument).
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
out = Path(sys.argv[1] if len(sys.argv) > 1 else '/private/tmp/deployedyet-notify-proof')

def block(path, start):
    """The declaration starting at `start`, through its matching closing brace."""
    source = (root / path).read_text()
    pos = source.index(start)
    depth, end = 0, source.index('{', pos)
    while True:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
        if depth == 0:
            return source[pos:end]

# Drop `private` so main.swift can build it with an injected permission; the body is untouched.
section = block('SettingsView.swift', 'private struct NotifySection').replace('private ', '')

main = r'''
import SwiftUI
import UserNotifications

@Observable @MainActor final class Store {
    var notifyFailed = true
    var notifyReady = true
    var notifyApproval = true
    var notifyTokenExpiry = true
    var notifyStuck = true
}

/// Settings is 860 wide with a 250 sidebar and a 1pt divider; 569 is the narrowest the window goes.
let detailWidth: CGFloat = 609, minDetailWidth: CGFloat = 569

MainActor.assumeIsolated {
    let app = NSApplication.shared
    app.setActivationPolicy(.accessory)
    let store = Store()
    let outDir = URL(fileURLWithPath: CommandLine.arguments[1])
    var reads = 0

    @MainActor func capture(_ status: UNAuthorizationStatus, _ name: String, dark: Bool, width: CGFloat = detailWidth) async {
        let root = Form {
            NotifySection(readStatus: { reads += 1; return status })
        }
        .formStyle(.grouped)
        .environment(store)
        .frame(width: width, height: 400)
        let host = NSHostingView(rootView: root)
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: width, height: 400), styleMask: [.titled], backing: .buffered, defer: false)
        window.appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
        window.contentView = host
        window.orderFront(nil)
        try? await Task.sleep(for: .seconds(1)) // .task reads the permission and re-renders
        host.layoutSubtreeIfNeeded()
        let rep = host.bitmapImageRepForCachingDisplay(in: host.bounds)!
        host.cacheDisplay(in: host.bounds, to: rep)
        let file = outDir.appendingPathComponent("notify-\(name)-\(dark ? "dark" : "light")\(width == detailWidth ? "" : "-\(Int(width))").png")
        try! rep.representation(using: .png, properties: [:])!.write(to: file)
        print("wrote \(file.path)")
        window.orderOut(nil)
    }

    Task { @MainActor in
        for dark in [false, true] {
            await capture(.denied, "denied", dark: dark)
            await capture(.notDetermined, "notdetermined", dark: dark)
            await capture(.authorized, "authorized", dark: dark)
        }
        await capture(.denied, "denied", dark: false, width: minDetailWidth)
        print("reads=\(reads)")
        exit(0)
    }
    app.run()
}
'''

out.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory(prefix='deployedyet-notify-capture-') as tmp:
    files = {'main.swift': main, 'Section.swift': 'import SwiftUI\nimport UserNotifications\n' + section}
    for name, text in files.items():
        Path(tmp, name).write_text(text)
    build = subprocess.run([*swiftc, '-o', 'harness', *files], cwd=tmp, capture_output=True, text=True)
    assert build.returncode == 0, build.stderr
    result = subprocess.run(['./harness', str(out)], cwd=tmp, check=True, capture_output=True, text=True, timeout=90).stdout
print(result, end='')

names = [f'notify-{s}-{m}.png' for s in ('denied', 'notdetermined', 'authorized') for m in ('light', 'dark')] + ['notify-denied-light-569.png']
for name in names:
    assert (out / name).stat().st_size > 1000, f'{name} is empty'
reads = int(result.rsplit('reads=', 1)[1])
assert reads >= 7, f'the section read the permission {reads} times for 7 captures'
for state in ('denied', 'notdetermined'):
    assert (out / f'notify-{state}-light.png').read_bytes() != (out / 'notify-authorized-light.png').read_bytes(), \
        f'{state} looks identical to authorized: the warning row is missing'
print(f'PASS notify section: {len(names)} captures in {out}')
