import SwiftUI

struct MenuView: View {
    @Environment(Store.self) private var store
    @State private var filter = DeployFilter()
    @State private var showRecentHistory = false
    @State private var showMonitoring = false
    @State private var expandedWorkflowDeployments: Set<String> = []
    @FocusState private var searchFocused: Bool
    /// Keyboard selection, by deploy id: ↑/↓ move it, Return opens it.
    @State private var selectedID: String?
    /// The selected row's project, so a refresh that replaces its deploy keeps the selection on that project.
    @State private var selectedProject: String?
    /// One monitor for the app, owned by the menu view that appeared last.
    @MainActor private static var keyMonitor: Any?
    /// The panel this menu is drawn in. Open panels and alert sheets are NSPanels too, so the key monitor checks identity.
    @State private var menuWindow: NSWindow?

    private var displayedRows: [Deploy] { showRecentHistory ? store.recentFetchedRows : store.rows }
    private var matchingRows: [Deploy] { displayedRows.filter(filter.matches) }

    /// Now first, then by day, like an activity feed: Failed, In progress, Today, This week, Earlier.
    private var sections: [(title: String, rows: [Deploy])] {
        let order = ["Failed", "In progress", "Today", "This week", "Earlier"]
        let groups = Dictionary(grouping: matchingRows) { d -> String in
            switch d.state {
            case .failed where !showRecentHistory && store.needsFailureAttention(d): "Failed" // older failures sort by date with the rest
            case .building where !showRecentHistory, .waiting where !showRecentHistory: "In progress"
            default:
                Calendar.current.isDateInToday(d.createdAt) ? "Today"
                    : Date.now.timeIntervalSince(d.createdAt) < 7 * 86_400 ? "This week" : "Earlier"
            }
        }
        return order.compactMap { title in groups[title].map { (title, $0) } }
    }

    /// Rows in the order the menu draws them, for keyboard selection.
    private var orderedRows: [Deploy] { sections.flatMap(\.rows) }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if store.accounts.isEmpty {
                empty("Connect Vercel, Cloudflare or GitHub and your menu bar will start answering.", button: "Add a token…")
            } else if store.projects.isEmpty && store.monitoringDegraded {
                empty("Couldn't check your accounts. Showing no deployment information yet.", button: "Open Settings…")
            } else if store.projects.isEmpty && store.lastSuccessfulChecks.isEmpty {
                empty("Checking your deploys…", button: nil)
            } else if store.projects.isEmpty {
                empty("No projects in your accounts yet. Deploy something and it shows up here.", button: "Open Settings…")
            } else if store.rows.isEmpty {
                empty("Nothing picked. Your menu bar is very calm.", button: "Pick projects…")
            } else {
                header
                Divider().padding(.horizontal, 14)
                filters
                if matchingRows.isEmpty {
                    VStack(alignment: .leading, spacing: 4) {
                        Text("No matching deployments").font(.callout.weight(.semibold))
                        Text("Try another search or clear your filters.").font(.caption).foregroundStyle(.secondary)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(14)
                } else {
                ScrollViewReader { proxy in
                ScrollView {
                    // Only label the parts of a row that differ between rows: one team or one provider is noise.
                    let showTeam = Set(displayedRows.map(\.team)).count > 1
                    let showProvider = Set(displayedRows.map(\.provider)).count > 1
                    LazyVStack(alignment: .leading, spacing: 0) {
                        ForEach(sections, id: \.title) { section in
                            if sections.count > 1 || section.title == "Failed" {
                                Text(section.title)
                                    .font(.caption.weight(.semibold))
                                    .foregroundStyle(section.title == "Failed" ? AnyShapeStyle(.red) : AnyShapeStyle(.secondary))
                                    .padding(.horizontal, 10)
                                    .padding(.top, 10)
                                    .padding(.bottom, 2)
                                    .accessibilityAddTraits(.isHeader)
                            }
                            // Keyed by the whole deploy, not its id: a row that went building → ready while the menu sat
                            // open (or hidden) was being reused as-is, spinner and all.
                            ForEach(section.rows, id: \.self) { deploy in
                                DeployRow(deploy: deploy, showTeam: showTeam, showProvider: showProvider, isSelected: deploy.id == selectedID, workflowsExpanded: Binding(
                                    get: { expandedWorkflowDeployments.contains(deploy.id) },
                                    set: { expanded in
                                        if expanded { expandedWorkflowDeployments.insert(deploy.id) }
                                        else { expandedWorkflowDeployments.remove(deploy.id) }
                                    }
                                ))
                            }
                        }
                    }
                    .padding(.horizontal, 4)
                    .padding(.bottom, 4)
                }
                .frame(maxHeight: showMonitoring ? 280 : 440)
                .fixedSize(horizontal: false, vertical: true)
                .onChange(of: selectedID) {
                    // ForEach is keyed by the whole deploy, so scroll to that, not the id.
                    if let deploy = orderedRows.first(where: { $0.id == selectedID }) { proxy.scrollTo(deploy) }
                }
                }
                }
            }

            if !store.accounts.isEmpty {
                monitoringStatus
            }

            Divider()

            HStack(spacing: 14) {
                Button { Task { await store.refreshNow() } } label: {
                    if store.refreshing {
                        ProgressView().controlSize(.small)
                            .accessibilityLabel("Refreshing deployments")
                    } else {
                        Label("Refresh", systemImage: "arrow.clockwise")
                    }
                }
                .keyboardShortcut("r")
                .disabled(store.refreshing)
                .accessibilityLabel(store.refreshing ? "Refreshing deployments" : "Refresh deployments")
                .help(store.refreshing ? "Refreshing deployments" : "Refresh now (⌘R)")
                Spacer()
                Button { openAndClose(URL(string: "https://buymeacoffee.com/someguy")) } label: {
                    Label("Buy me a coffee", systemImage: "cup.and.saucer")
                }
                .help("Buy me a coffee")
                Button(action: showSettings) { Label("Settings", systemImage: "gearshape") }
                    .keyboardShortcut(",")
                    .help("Settings (⌘,)")
                Button { NSApp.terminate(nil) } label: { Label("Quit", systemImage: "power") }
                    .keyboardShortcut("q")
                    .help("Quit Deployed Yet? (⌘Q)")
            }
            .labelStyle(.iconOnly)
            .buttonStyle(.borderless)
            .foregroundStyle(.secondary)
            .padding(.horizontal, 14)
            .padding(.vertical, 10)
        }
        .frame(width: 380)
        .background(WindowReader { menuWindow = $0 })
        .onChange(of: orderedRows.map(\.id)) { old, new in
            // A filter or refresh dropped the selected row: follow the same project's newer deploy, else keep the
            // same position, or clear when nothing is left.
            guard let id = selectedID, !new.contains(id) else { return }
            if let same = orderedRows.first(where: { projectKey($0) == selectedProject }) {
                selectedID = same.id
            } else {
                selectedID = new.isEmpty ? nil : new[min(old.firstIndex(of: id) ?? 0, new.count - 1)]
            }
        }
        .onChange(of: selectedID) {
            if let row = orderedRows.first(where: { $0.id == selectedID }) { selectedProject = projectKey(row) }
            else if selectedID == nil { selectedProject = nil }
        }
        .onChange(of: store.menuOpen) { if !store.menuOpen { selectedID = nil } }
        // A local monitor sees keys before the search field's editor does, so ↑/↓ work while typing a query.
        // Not removed on disappear: MenuBarExtra doesn't reliably call onAppear on every open, and the window
        // check keeps it inert everywhere else. Replaced, not added to, so there is only ever one.
        .onAppear {
            if let old = Self.keyMonitor { NSEvent.removeMonitor(old) }
            Self.keyMonitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { event in
                // Only this menu's panel: not Settings, the folder picker or an alert.
                guard let window = event.window, window === menuWindow else { return event }
                return handleKey(event) ? nil : event
            }
        }
    }

    private func projectKey(_ deploy: Deploy) -> String { "\(deploy.provider.rawValue)/\(deploy.projectID)" }

    /// ↓/↑ select, Return opens the deploy, ⌥Return its site, →/← show and hide workflows. Returns false to pass the key on.
    private func handleKey(_ event: NSEvent) -> Bool {
        let mods = event.modifierFlags.intersection([.command, .control, .option, .shift])
        guard mods.subtracting(.option).isEmpty, !store.rows.isEmpty else { return false }
        // An input method is composing: arrows pick candidates and Return commits the text.
        let editor = menuWindow?.firstResponder as? NSTextView
        if editor?.hasMarkedText() == true { return false }
        let rows = orderedRows
        let index = rows.firstIndex { $0.id == selectedID }
        let selected = index.map { rows[$0] }
        switch event.keyCode {
        case 125 where mods.isEmpty: // ↓
            guard !rows.isEmpty else { return false }
            selectedID = rows[index.map { min($0 + 1, rows.count - 1) } ?? 0].id
        case 126 where mods.isEmpty: // ↑, stays on the first row
            guard let index else { return false }
            selectedID = rows[max(index - 1, 0)].id
        case 36, 76: // Return, keypad Enter
            guard let selected, let url = mods.contains(.option) ? selected.siteURL : selected.url else { return false }
            openDeploy(url)
        // ←/→ move the caret while there's a query to edit.
        case 124 where mods.isEmpty && filter.query.isEmpty: // →
            guard let selected, selected.workflows?.isEmpty == false else { return false }
            expandedWorkflowDeployments.insert(selected.id)
        case 123 where mods.isEmpty && filter.query.isEmpty: // ←
            guard let selected, selected.workflows?.isEmpty == false else { return false }
            expandedWorkflowDeployments.remove(selected.id)
        default:
            return false
        }
        return true
    }

    private var monitoringStatus: some View {
        TimelineView(.periodic(from: .now, by: 1)) { context in
            let expiring = store.accounts.filter { TokenExpiry.isSoon($0.tokenExpires, now: context.date) }
            DisclosureGroup(isExpanded: $showMonitoring) {
                ScrollView {
                    VStack(alignment: .leading, spacing: 8) {
                        ForEach(store.accounts) { account in
                            VStack(alignment: .leading, spacing: 2) {
                                Text(account.label).fontWeight(.semibold)
                                if let checked = store.lastSuccessfulChecks[account.id] {
                                    Text("Last full check: \(checked.shortAgo(at: context.date))")
                                } else {
                                    Text("Never checked")
                                }
                                if let error = store.errors[account.id] {
                                    Text(error).foregroundStyle(.red)
                                }
                                if let retry = store.backoff[account.id], retry > context.date {
                                    Text("Cooldown: \(Int(ceil(retry.timeIntervalSince(context.date))))s remaining")
                                }
                                if let expires = account.tokenExpires, TokenExpiry.isSoon(expires, now: context.date) {
                                    Text("Token expires \(TokenExpiry.relative(expires, now: context.date))").foregroundStyle(.orange)
                                }
                            }
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .accessibilityElement(children: .combine)
                        }
                    }
                    .padding(.top, 6)
                }
                .frame(maxHeight: 160)
                .fixedSize(horizontal: false, vertical: true)
                if store.monitoringDegraded {
                    Button("Open Settings…", action: showSettings)
                        .accessibilityLabel("Open Settings to resolve monitoring issues")
                        .padding(.top, 6)
                } else if let account = expiring.first {
                    Button("Open Settings…") { showSettings(account: account.id) }
                        .accessibilityLabel("Open Settings to replace the \(account.label) token")
                        .padding(.top, 6)
                }
            } label: {
                // Expiring tokens warn here only: deploy state stays the headline and the icon.
                if store.monitoringDegraded {
                    Label("Monitoring needs attention", systemImage: "exclamationmark.triangle.fill").foregroundStyle(.red)
                } else if let first = expiring.first {
                    Label(expiring.count == 1 ? TokenExpiry.menuLine(first, now: context.date) ?? "" : "\(expiring.count) tokens expire soon",
                          systemImage: "exclamationmark.triangle.fill")
                        .foregroundStyle(.orange)
                } else {
                    Label("Monitoring status", systemImage: "checkmark.circle").foregroundStyle(.secondary)
                }
            }
            .font(.caption)
            .padding(.horizontal, 14)
            .padding(.vertical, 8)
        }
    }

    private var filters: some View {
        VStack(spacing: 8) {
            HStack(spacing: 6) {
                Button { searchFocused = true } label: { Image(systemName: "magnifyingglass") }
                    .buttonStyle(.borderless)
                    .keyboardShortcut("f")
                    .accessibilityLabel("Focus deployment search")
                    .help("Search deployments (⌘F)")
                TextField("Search deployments", text: $filter.query)
                    .textFieldStyle(.roundedBorder)
                    .focused($searchFocused)
                    .accessibilityLabel("Search deployments")
            }
            HStack(spacing: 8) {
                Picker("Provider", selection: $filter.provider) {
                    Text("All providers").tag(nil as Provider?)
                    ForEach(Provider.allCases, id: \.self) { provider in
                        Text(provider.name).tag(Optional(provider))
                    }
                }
                .accessibilityLabel("Filter by provider")
                Picker("State", selection: $filter.state) {
                    Text("All states").tag(nil as DeployState?)
                    ForEach([DeployState.failed, .building, .waiting, .ready, .canceled], id: \.self) { state in
                        Text(state.label).tag(Optional(state))
                    }
                }
                .accessibilityLabel("Filter by deployment state")
                Button("Clear") { filter = DeployFilter() }
                    .help("Clear search and filters")
                    .accessibilityLabel("Clear search and filters")
            }
            .labelsHidden()
            Toggle("Show recent fetched history", isOn: $showRecentHistory)
                .help("Show deployments already fetched for selected projects. This is not a complete history.")
            if showRecentHistory {
                Text("Recent fetched history only; provider results may be limited.")
                    .font(.caption).foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            HStack {
                Text("\(matchingRows.count) of \(displayedRows.count) deployments")
                    .font(.caption).foregroundStyle(.secondary)
                Spacer()
                Text("↑↓ to select, Return to open")
                    .font(.caption).foregroundStyle(.tertiary)
                    .help("Arrow keys move through deployments. Return opens the deploy, Option-Return opens the site, → and ← show and hide workflows.")
            }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 8)
    }

    /// Big answer up top: a badge matching the menu bar glyph, the headline, and a one-line summary.
    private var header: some View {
        HStack(spacing: 12) {
            StatusBadge(state: store.monitoringDegraded ? .failed : store.overall)
            VStack(alignment: .leading, spacing: 2) {
                // Ticks so a single build's "about 40s left" counts down.
                TimelineView(.periodic(from: .now, by: 1)) { context in
                    Text(store.headline(at: context.date)).font(.headline)
                }
                Text(summary).font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
        }
        .padding(.horizontal, 14)
        .padding(.top, 14)
        .padding(.bottom, 10)
    }

    private var summary: String {
        let rows = store.rows
        let providers = Set(rows.map(\.provider)).count
        let projects = Set(rows.map(\.projectID)).count
        var parts = ["\(projects) project\(projects == 1 ? "" : "s")"]
        if providers > 1 { parts.append("\(providers) providers") }
        if let newest = rows.map(\.createdAt).max(), store.overall != .building, store.overall != .waiting { // not deployed yet
            parts.append("last deploy \(newest.formatted(.relative(presentation: .named)))")
        }
        return parts.joined(separator: " · ")
    }

    private func empty(_ text: String, button: String?) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(text).foregroundStyle(.secondary)
            if let button { Button(button, action: showSettings) }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(14)
    }

    private func showSettings() { showSettings(account: nil) }

    private func showSettings(account: UUID?) {
        closeMenu()
        SettingsWindow.show(store, account: account)
    }
}

/// Reports the window hosting this view.
struct WindowReader: NSViewRepresentable {
    let onWindow: (NSWindow?) -> Void

    func makeNSView(context: Context) -> NSView { ReaderView(onWindow: onWindow) }
    func updateNSView(_ nsView: NSView, context: Context) {}

    final class ReaderView: NSView {
        let onWindow: (NSWindow?) -> Void
        init(onWindow: @escaping (NSWindow?) -> Void) {
            self.onWindow = onWindow
            super.init(frame: .zero)
        }
        required init?(coder: NSCoder) { nil }
        override func viewDidMoveToWindow() {
            let window = window
            DispatchQueue.main.async { self.onWindow(window) }
        }
    }
}

/// Row status mark. Ready is a quiet dot (most rows are ready); trouble and progress get the weight.
struct StatusIcon: View {
    let state: DeployState
    /// A failure from more than a week ago: still marked, but muted.
    var stale = false

    var body: some View {
        Group {
            switch state {
            case .building: ProgressView().controlSize(.mini)
            // Still, not spinning: nothing runs until someone approves or a timer ends.
            case .waiting: Image(systemName: "pause.circle.fill").foregroundStyle(DeployState.waiting.color)
            case .ready: Circle().fill(.green).frame(width: 7, height: 7)
            case .failed: Image(systemName: "exclamationmark.circle.fill").foregroundStyle(stale ? AnyShapeStyle(.secondary) : AnyShapeStyle(.red))
            case .canceled: Circle().strokeBorder(.secondary, lineWidth: 1.5).frame(width: 7, height: 7)
            }
        }
        .font(.system(size: 13))
        .frame(width: 16, height: 16)
        .accessibilityElement()
        .accessibilityLabel(state.label)
    }
}

/// Header badge: the menu bar answer, as a soft tinted chip rather than a loud filled circle.
struct StatusBadge: View {
    let state: DeployState?

    var body: some View {
        let (symbol, color): (String, Color) = switch state {
        case .failed: ("exclamationmark", .red)
        case .building, .waiting: ("questionmark", .orange)
        case .ready, .canceled: ("checkmark", .green)
        case nil: ("questionmark", .gray)
        }
        Image(systemName: symbol)
            .font(.system(size: 12, weight: .bold))
            .foregroundStyle(color)
            .frame(width: 28, height: 28)
            .background(color.opacity(0.16), in: .circle)
            .contentTransition(.symbolEffect(.replace))
            .accessibilityHidden(true)
    }
}

/// The MenuBarExtra panel is the key window while open; closing it is how the menu "dismisses".
@MainActor func closeMenu() {
    NSApp.keyWindow?.close()
}

/// Opening a deploy, workflow or site from the menu, by click or keyboard.
@MainActor func openDeploy(_ url: URL?) {
    guard url != nil else { return }
    Analytics.shared.capture(.deploymentOpened)
    openAndClose(url)
}

@MainActor func openAndClose(_ url: URL?) {
    // Links are built from API data: only ever hand the browser a web page, never a file:// or app scheme.
    guard let url, url.scheme == "https" else { return }
    closeMenu()
    NSWorkspace.shared.open(url)
}

struct DeployRow: View {
    @Environment(Store.self) private var store
    let deploy: Deploy
    var showTeam = true
    var showProvider = true
    var isSelected = false
    @Binding var workflowsExpanded: Bool
    @State private var hovering = false

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            summaryRow
            if let workflows = deploy.workflows, !workflows.isEmpty {
                DisclosureGroup(workflows.count == 1 ? "1 workflow" : "\(workflows.count) workflows", isExpanded: $workflowsExpanded) {
                    VStack(alignment: .leading, spacing: 6) {
                        ForEach(workflows) { workflow in
                            Button { open(workflow.url) } label: {
                                HStack(alignment: .firstTextBaseline, spacing: 6) {
                                    StatusIcon(state: workflow.state)
                                    Text(workflow.name).lineLimit(2)
                                    Spacer(minLength: 4)
                                    VStack(alignment: .trailing, spacing: 1) {
                                        // A failed job and step can run long: one line here, whole in the row above and the tooltip.
                                        Text(workflow.detail).foregroundStyle(.secondary).lineLimit(1)
                                        if workflow.attempt > 1 {
                                            Text("Attempt \(workflow.attempt)").foregroundStyle(.tertiary)
                                        }
                                    }
                                    Image(systemName: "arrow.up.right").foregroundStyle(.tertiary)
                                }
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .contentShape(.rect)
                            }
                            .buttonStyle(.plain)
                            .disabled(workflow.url == nil)
                            .help(workflow.state == .failed ? "\(workflow.detail)\n\nOpen this workflow run on GitHub" : "Open this workflow run on GitHub")
                            .accessibilityLabel("\(workflow.name), \(workflow.detail), attempt \(workflow.attempt)")
                        }
                    }
                    .padding(.top, 4)
                }
                .font(.caption)
                .padding(.leading, 34)
                .padding(.trailing, 10)
                .padding(.bottom, 7)
            }
        }
    }

    private var summaryRow: some View {
        HStack(alignment: .top, spacing: 10) {
            StatusIcon(state: deploy.state, stale: deploy.state == .failed && !store.needsFailureAttention(deploy))
                .padding(.top, 1) // optical: centers on the project name's line

            VStack(alignment: .leading, spacing: 2) {
                HStack(alignment: .firstTextBaseline) {
                    Text(deploy.projectName).fontWeight(.medium).lineLimit(1) // a long name truncates; the timer stays whole
                    if !deploy.isProduction {
                        Text("preview").font(.caption).foregroundStyle(.secondary).fixedSize()
                    }
                    if store.isAcknowledged(deploy) {
                        Text("acknowledged").font(.caption).foregroundStyle(.secondary)
                    }
                    Spacer()
                    if deploy.state == .building || deploy.state == .waiting {
                        TimelineView(.periodic(from: .now, by: 1)) { context in
                            let elapsed = Duration.seconds(max(0, context.date.timeIntervalSince(deploy.createdAt)))
                            // An approval can take days: "waiting 15d", not a 21600:00 clock.
                            let clock = deploy.state == .waiting && elapsed >= .seconds(3600)
                                ? elapsed.formatted(.units(allowed: [.days, .hours, .minutes], width: .narrow, maximumUnitCount: 1))
                                : elapsed.formatted(.time(pattern: .minuteSecond))
                            let timer = Text("\(deploy.state == .waiting ? "waiting" : "building") \(clock)")
                                .foregroundStyle(deploy.state.color)
                            let estimate = store.buildPhase(deploy, at: context.date) // nil while waiting
                            (estimate.map { timer + Text(" · \(BuildEstimate.rowText($0))").foregroundStyle(.secondary) } ?? timer)
                                .font(.caption)
                                .monospacedDigit()
                                .fixedSize()
                        }
                    } else {
                        TimelineView(.periodic(from: .now, by: 10)) { context in
                            // wrangler deploys have no build phase, so flag fresh ones for ~2 minutes instead.
                            let fresh = deploy.isManual && context.date.timeIntervalSince(deploy.createdAt) < 120
                            Text(fresh ? "just shipped" : deploy.createdAt.shortAgo(at: context.date))
                                .font(.caption)
                                .foregroundStyle(fresh ? AnyShapeStyle(DeployState.ready.color)
                                    : store.needsFailureAttention(deploy) ? AnyShapeStyle(DeployState.failed.color) : AnyShapeStyle(.secondary))
                                .monospacedDigit()
                        }
                    }
                }
                if let message = deploy.message?.components(separatedBy: .newlines).first, !message.isEmpty {
                    Text(message).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                }
                if let detail = visibleDetail {
                    Text(detail).font(.caption).foregroundStyle(.secondary).lineLimit(2)
                }
                HStack(spacing: 4) {
                    if showProvider {
                        ProviderLogo(provider: deploy.provider, size: 9)
                            .opacity(0.8)
                            .padding(.trailing, 1)
                    }
                    // Vercel-style meta line: where it came from (branch + short SHA), then where it went.
                    if let branch = deploy.branch {
                        Image(systemName: "arrow.triangle.branch").imageScale(.small)
                        Text(branch).lineLimit(1).truncationMode(.middle)
                    }
                    if let sha = deploy.shortCommit {
                        Text(sha).monospaced()
                    }
                    if let tail = metaTail {
                        Text(tail).lineLimit(1)
                    }
                }
                .font(.caption2)
                .foregroundStyle(.tertiary)
            }

            if deploy.state == .building || deploy.state == .waiting {
                let isWatched = store.watched.contains(deploy.id)
                Button { store.toggleWatch(deploy.id) } label: {
                    Image(systemName: isWatched ? "bell.fill" : "bell")
                        .foregroundStyle(isWatched ? AnyShapeStyle(.tint) : AnyShapeStyle(.secondary))
                }
                .buttonStyle(.borderless)
                .help(isWatched ? "Watching. You'll get a notification when it finishes." : "Notify me when this finishes")
                .accessibilityLabel(isWatched ? "Stop watching" : "Notify me when this finishes")
            }
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 7)
        .background(hovering || isSelected ? Color.primary.opacity(0.08) : .clear, in: .rect(cornerRadius: 6))
        .contentShape(.rect)
        .onHover { hovering = $0 }
        .onTapGesture { open(deploy.url) }
        // VoiceOver: one element per row that reads like the row looks, with the extras as named actions.
        .accessibilityElement(children: .combine)
        .accessibilityLabel(accessibilitySummary)
        .accessibilityAddTraits(isSelected ? [.isButton, .isSelected] : .isButton)
        .accessibilityAction { open(deploy.url) }
        .accessibilityAction(named: store.watched.contains(deploy.id) ? "Stop watching" : "Notify me when it finishes") {
            if deploy.state == .building || deploy.state == .waiting { store.toggleWatch(deploy.id) }
        }
        .accessibilityAction(named: "Open site") { open(deploy.siteURL) }
        .accessibilityAction(named: "Production only") { store.toggleProductionOnly(deploy.projectID) }
        .accessibilityActions {
            if deploy.state == .failed {
                Button(store.isAcknowledged(deploy) ? "Mark as unacknowledged" : "Acknowledge failure") {
                    store.toggleFailureAcknowledgement(deploy)
                }
            }
        }
        .help(visibleDetail.map { "\($0)\n\nOpen this deploy. Right-click for more." } ?? "Open this deploy. Right-click for more.")
        .contextMenu {
            Button("Open deploy") { open(deploy.url) }
            Button("Open site") { open(deploy.siteURL) }.disabled(deploy.siteURL == nil)
            Button("Open project") { open(deploy.projectURL) }.disabled(deploy.projectURL == nil)
            Button("Copy site URL") {
                NSPasteboard.general.clearContents()
                NSPasteboard.general.setString(deploy.siteURL?.absoluteString ?? "", forType: .string)
            }
            .disabled(deploy.siteURL == nil)
            Divider()
            if deploy.state == .failed {
                Button(store.isAcknowledged(deploy) ? "Mark as unacknowledged" : "Acknowledge failure") {
                    store.toggleFailureAcknowledgement(deploy)
                }
            }
            if store.trackPreviews {
                Toggle("Production only", isOn: Binding(
                    get: { store.productionOnly.contains(deploy.projectID) },
                    set: { _ in store.toggleProductionOnly(deploy.projectID) }
                ))
            }
            Button("Stop tracking \(deploy.projectName)") { store.untrack(deploy.projectID) }
        }
    }

    private func open(_ url: URL?) { openDeploy(url) }

    /// "· Team · built in 48s", leaving out whatever is the same on every row.
    private var metaTail: String? {
        let bare = deploy.branch == nil && deploy.shortCommit == nil
        let team: String? = showTeam || bare ? deploy.team : nil
        let built: String? = deploy.duration.map {
            "built in " + Duration.seconds($0).formatted(.units(allowed: [.minutes, .seconds], width: .narrow))
        }
        let parts = [team, built].compactMap { $0 }
        if parts.isEmpty { return nil }
        return (bare ? "" : "· ") + parts.joined(separator: " · ")
    }

    /// Why it failed, or what it's waiting on.
    private var visibleDetail: String? {
        switch deploy.state {
        case .failed: deploy.failureDetail
        case .waiting: deploy.waitingDetail
        default: nil
        }
    }

    private var accessibilitySummary: String {
        let when = deploy.createdAt.formatted(.relative(presentation: .named))
        // ponytail: worked out when the row redraws, not every second like the visible text.
        let estimate = store.buildPhase(deploy, at: .now).map(BuildEstimate.spoken)
        // With no detail to say what it waits on, it's most often a reviewer.
        let state = deploy.state == .waiting && deploy.waitingDetail == nil ? "Waiting for approval" : deploy.state.label
        return [deploy.projectName, deploy.isProduction ? nil : "preview", state, estimate, store.isAcknowledged(deploy) ? "acknowledged" : nil, when,
                deploy.message?.components(separatedBy: .newlines).first, visibleDetail, deploy.branch.map { "branch \($0)" }, deploy.team]
            .compactMap { $0 }.joined(separator: ", ")
    }
}

extension Date {
    /// "5m ago", but "just now" for the first seconds, where Foundation says "in 0s" (or "in 3s" when a provider's clock runs ahead).
    func shortAgo(at now: Date) -> String {
        now.timeIntervalSince(self) < 10 ? "just now" : formatted(.relative(presentation: .numeric, unitsStyle: .narrow))
    }
}
