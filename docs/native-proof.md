# Proving app UI changes without screen access

Agent sessions often lack Screen Recording and Accessibility permission, so `screencapture`, `agent-desktop` and computer-use tools can't see or click the app. Two things still work:

- **In-process window capture.** A small `swiftc`-built harness opens an `NSWindow` hosting the production SwiftUI view and captures its own window with `view.bitmapImageRepForCachingDisplay(in:)` + `view.cacheDisplay(in:to:)`, then writes a PNG. No permission needed, and it renders the real view, not a mock.
- **Runtime counters.** The same harness can stub `Store` and count property reads to measure how often a view re-renders. `app/Tests/appearance-idle-proof.py` does this for the Appearance icon preview.

How to build one. `app/Tests/appearance-idle-proof.py` is a counter example; `app/Tests/notify-section-capture.py` captures PNGs (light and dark, several injected states) and is the one to copy for a screenshot:

1. Extract the production declaration verbatim from `app/Sources` by matching braces. Turn `private struct` into `struct` so another file can host it.
2. Pull in only the model types it needs (`IconColor`, `IconStyle`, `DeployState`, …). `Models.swift` as a whole drags in the provider clients.
3. Stub `Store` with just the properties the view reads, as an `@Observable @MainActor` class.
4. Keep top-level code in `main.swift`, and put `@MainActor` on helpers that read the stub.
5. Don't call `UNUserNotificationCenter.current()` from a harness: an unbundled binary has no bundle and it crashes. Inject what the view would read instead (see `NotifySection.readStatus`).
6. The harness window is never key, so toggles and buttons draw in their inactive (grey) style. That's the capture, not the view.
7. Build with `-plugin-path <Xcode>/Platforms/MacOSX.platform/Developer/usr/lib/swift/host/plugins` (the harness scripts add it when that folder exists). Some Xcode installs leave SwiftUI's macro plugins off `swiftc`'s default path, and `@State` then fails with "plugin for module 'SwiftUIMacros' not found".

Driving keys: `app/Tests/menu-keyboard-proof.py` hosts the menu in an `NSPanel` and posts `NSEvent.keyEvent(...)` with `NSApp.postEvent`, which local monitors see; `NSApp.sendEvent` skips them. Local monitors run in no fixed order, so a second monitor can't tell whether the first consumed a key: wrap the registration call instead. Calling `app.activate(ignoringOtherApps:)` before `makeKeyAndOrderFront` usually makes the panel key, so posted characters reach a focused text field; when it doesn't, insert text through the field editor.

What this can't show: hover tooltips, VoiceOver and real clicks. SwiftUI builds no accessibility tree in the harness (no assistive client), so accessibility traits can't be read there either. Say so in the PR instead of claiming them.
