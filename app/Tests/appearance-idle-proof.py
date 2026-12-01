#!/usr/bin/env python3
"""Host the real Appearance pane in a window and count how often its icon preview re-renders.

With "Animate icon" off, the preview is static and must not re-render; with it on, it must keep animating.
Needs a logged-in macOS session (it opens a window for a few seconds). Synthetic settings only, never user data.
"""
from pathlib import Path
import re
import subprocess
import tempfile

root = Path(__file__).resolve().parents[2] / 'app/Sources'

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

pane = block('SettingsView.swift', 'private struct AppearancePane').replace('private struct', 'struct', 1)
glyph = block('DeployedYetApp.swift', 'enum Glyph')
models = '\n'.join(block('Models.swift', f'enum {name}') for name in ('IconColor', 'IconStyle', 'DeployState'))

main = r'''
import SwiftUI
import Observation

/// Stub with only what AppearancePane binds. The preview reads `iconStyle` once per glyph (3 glyphs) per render.
@Observable @MainActor final class Store {
    var animateIcon = false
    var iconOnlyWhenBusy = false
    var iconColor: IconColor = .automatic
    @ObservationIgnored var styleReads = 0
    private var _iconStyle: IconStyle = IconStyle.allCases[0]
    var iconStyle: IconStyle {
        get { styleReads += 1; access(keyPath: \.iconStyle); return _iconStyle }
        set { withMutation(keyPath: \.iconStyle) { _iconStyle = newValue } }
    }
}

if NSWorkspace.shared.accessibilityDisplayShouldReduceMotion { print("reduce-motion"); exit(0) } // the preview never animates then

MainActor.assumeIsolated {
    let app = NSApplication.shared
    app.setActivationPolicy(.accessory)
    let store = Store()
    let window = NSWindow(contentViewController: NSHostingController(rootView: AppearancePane().environment(store).frame(width: 520, height: 480)))
    window.orderFront(nil)
    @MainActor func renders(during seconds: Double) async -> Int {
        let start = store.styleReads
        try? await Task.sleep(for: .seconds(seconds))
        return store.styleReads - start
    }
    Task { @MainActor in
        try? await Task.sleep(for: .seconds(1)) // first draw settles
        let off = await renders(during: 3)
        store.animateIcon = true // flipping it on at runtime must start the animation
        try? await Task.sleep(for: .seconds(0.5))
        let on = await renders(during: 3)
        print("off=\((off + 2) / 3) on=\(on / 3)") // renders, not reads; any read while static rounds up to a render
        exit(0)
    }
    app.run()
}
'''

with tempfile.TemporaryDirectory() as tmp:
    files = {'main.swift': main, 'Pane.swift': 'import SwiftUI\n' + pane, 'Glyph.swift': 'import AppKit\n@MainActor\n' + glyph,
             'Models.swift': 'import SwiftUI\n' + models}
    for name, text in files.items():
        Path(tmp, name).write_text(text)
    build = subprocess.run(['swiftc', '-O', '-o', 'harness', *files], cwd=tmp, capture_output=True, text=True)
    assert build.returncode == 0, build.stderr
    out = subprocess.run(['./harness'], cwd=tmp, check=True, capture_output=True, text=True, timeout=60).stdout
    if 'reduce-motion' in out:
        raise SystemExit('SKIP appearance preview: Reduce Motion is on, so the preview never animates on this Mac')
    off, on = map(int, re.search(r'off=(\d+) on=(\d+)', out).groups())

assert off == 0, f'static preview re-rendered {off} times in 3 s with Animate icon off'
assert on > 10, f'preview rendered only {on} times in 3 s with Animate icon on; animation stopped'
print(f'PASS appearance preview: 0 renders while static, {on} in 3 s while animating')
