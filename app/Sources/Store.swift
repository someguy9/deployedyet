import AppKit
import Observation
import UserNotifications

@MainActor @Observable
final class Store {
    private struct FailureAcknowledgement: Hashable, Codable {
        let accountID: UUID
        let projectID: String
        let deploymentID: String
        let createdAt: Date
        let failureSignature: String?
    }

    private var acknowledgedFailures: Set<FailureAcknowledgement> {
        didSet { save(acknowledgedFailures, "acknowledgedFailures") }
    }
    var accounts: [Account] { didSet { save(accounts, "accounts") } }
    var selected: Set<String> {
        didSet {
            save(selected, "selected")
            // Untracked (from the menu or Settings): forget its build times too.
            if buildSamples.keys.contains(where: { !selected.contains($0) }) {
                buildSamples = buildSamples.filter { selected.contains($0.key) }
            }
            updateWobble()
        }
    }
    /// Recent finished build times per picked project, for the "~40s left" estimate. Learned across polls because
    /// Cloudflare only returns a project's latest build. Stays on this Mac, like the rest of UserDefaults.
    // ponytail: production and preview builds share one list; split by isProduction if previews build very differently.
    private var buildSamples: [String: [BuildEstimate.Sample]] { didSet { save(buildSamples, "buildSamples") } }
    /// Projects that ignore previews even when `trackPreviews` is on.
    /// Every project id the app has seen, so a new one can be picked on arrival and an unticked one stays unticked.
    /// nil until the first full refresh after an upgrade, which records what's there without picking any of it.
    private var known: Set<String>? { didSet { save(known, "knownProjects") } }
    var productionOnly: Set<String> {
        didSet {
            save(productionOnly, "productionOnly")
            forgetSeen()
            updateWobble()
        }
    }
    var trackPreviews: Bool {
        didSet {
            UserDefaults.standard.set(trackPreviews, forKey: "trackPreviews")
            if trackPreviews != oldValue { Analytics.shared.capture(.settingChanged(.trackPreviews, trackPreviews)) }
            forgetSeen()
            updateWobble()
        }
    }
    var notifyFailed: Bool { didSet {
        UserDefaults.standard.set(notifyFailed, forKey: "notifyFailed")
        if notifyFailed != oldValue { Analytics.shared.capture(.settingChanged(.notifyFailed, notifyFailed)) }
    } }
    var notifyReady: Bool { didSet {
        UserDefaults.standard.set(notifyReady, forKey: "notifyReady")
        if notifyReady != oldValue { Analytics.shared.capture(.settingChanged(.notifyReady, notifyReady)) }
    } }
    var notifyApproval: Bool { didSet {
        UserDefaults.standard.set(notifyApproval, forKey: "notifyApproval")
        if notifyApproval != oldValue { Analytics.shared.capture(.settingChanged(.notifyApproval, notifyApproval)) }
    } }
    var notifyTokenExpiry: Bool { didSet { UserDefaults.standard.set(notifyTokenExpiry, forKey: "notifyTokenExpiry") } }
    var notifyStuck: Bool { didSet { UserDefaults.standard.set(notifyStuck, forKey: "notifyStuck") } }
    /// Deploys already notified as stuck, and when, kept on disk so a relaunch mid-build stays quiet. Pruned by age,
    /// not by what's in view: a stuck build that drops out of one poll (an API blip, untrack and re-track) mustn't alert twice.
    private var stuckNotified: [String: Date] { didSet { save(stuckNotified, "stuckNotified") } }
    /// The account Settings should show next (a token warning or notification asked for it). Settings clears it.
    var settingsAccount: UUID?
    var watched: Set<String> = []
    private(set) var projects: [Project] = []
    private(set) var errors: [UUID: String] = [:]
    private(set) var lastSuccessfulChecks: [UUID: Date] = [:]
    private var lastAttempt: Date?
    var monitoringDegraded: Bool { !errors.isEmpty }
    /// Menu bar wobble frame while something builds. Only the label reads it.
    private(set) var wobbleFrame = 0
    /// One-shot ?→✓ / ?→! animation when the last build lands.
    private(set) var morph: (to: DeployState, frame: Int)?
    /// True for a few minutes after a build lands, so Automatic icon color keeps the ✓ green that long.
    private(set) var freshLanding = false
    private var freshTask: Task<Void, Never>?
    var iconColor: IconColor { didSet { UserDefaults.standard.set(iconColor.rawValue, forKey: "iconColor") } }
    var iconStyle: IconStyle { didSet { UserDefaults.standard.set(iconStyle.rawValue, forKey: "iconStyle") } }
    /// The ? rocks while building and morphs into the answer; off keeps the icon still.
    var animateIcon: Bool { didSet {
        UserDefaults.standard.set(animateIcon, forKey: "animateIcon")
        if animateIcon != oldValue { Analytics.shared.capture(.settingChanged(.animateIcon, animateIcon)) }
        updateWobble()
    } }
    /// Show the menu bar icon only while something needs a look.
    var iconOnlyWhenBusy: Bool { didSet {
        UserDefaults.standard.set(iconOnlyWhenBusy, forKey: "iconOnlyWhenBusy")
        if iconOnlyWhenBusy != oldValue { Analytics.shared.capture(.settingChanged(.iconOnlyWhenBusy, iconOnlyWhenBusy)) }
    } }
    /// Keeps a hidden-when-idle icon around for a few seconds after a build lands, so the ✓ / ! is seen.
    private(set) var justLanded = false
    /// The menu panel is open; a hidden-when-idle icon must not vanish from under it.
    var menuOpen = false { didSet { if menuOpen && !oldValue { menuDidOpen() } } }
    /// Opt-in: watch a folder of git repos and check right after a push (see PushWatcher).
    var watchPushes: Bool { didSet {
        UserDefaults.standard.set(watchPushes, forKey: "watchPushes")
        if watchPushes != oldValue { Analytics.shared.capture(.settingChanged(.watchPushes, watchPushes)) }
        updatePushWatcher()
    } }
    var pushFolder: String? { didSet { UserDefaults.standard.set(pushFolder, forKey: "pushFolder"); updatePushWatcher() } }
    private var pushWatcher: PushWatcher?
    /// After a push: check every 5s for a minute, or until the new build shows up.
    private var burstUntil: Date?
    private var napTask: Task<Void, Never>?
    private var lastOverall: DeployState?
    private var morphTask: Task<Void, Never>?
    private var justFinished = false

    /// Last known state of every tracked deploy, and which picked projects we've already looked at.
    private var seen: [String: DeployState] = [:]
    private var seenProjects: Set<String> = []
    /// Deploys seen waiting for approval, and when each went back to building. GitHub keeps a run's first start
    /// through an approval, so without these a build approved after a day reads as a day into a 2m build, and its
    /// finish (wait included) would be learned as a build time. In memory only (see docs/build-estimates.md).
    private var waited: Set<String> = []
    private(set) var resumedAt: [String: Date] = [:]
    private var lastNotifyPass: Date?
    private(set) var refreshing = false
    private var lastFull: Date?
    private var lastPicked: Date?
    private var fullUnreachable: [UUID: [TeamRef]] = [:]
    private var accountErrors: [UUID: String] = [:]
    private(set) var backoff: [UUID: Date] = [:]
    private var credentialVersions: [UUID: Int] = [:]
    private var wobbleTask: Task<Void, Never>?
    private let notificationDelegate = NotificationDelegate()

    init() {
        acknowledgedFailures = Self.load("acknowledgedFailures") ?? []
        accounts = Self.load("accounts") ?? []
        selected = Self.load("selected") ?? []
        buildSamples = Self.load("buildSamples") ?? [:]
        known = Self.load("knownProjects")
        productionOnly = Self.load("productionOnly") ?? []
        trackPreviews = UserDefaults.standard.object(forKey: "trackPreviews") as? Bool ?? true
        notifyFailed = UserDefaults.standard.object(forKey: "notifyFailed") as? Bool ?? true
        notifyReady = UserDefaults.standard.object(forKey: "notifyReady") as? Bool ?? true
        notifyApproval = UserDefaults.standard.object(forKey: "notifyApproval") as? Bool ?? true
        notifyTokenExpiry = UserDefaults.standard.object(forKey: "notifyTokenExpiry") as? Bool ?? true
        notifyStuck = UserDefaults.standard.object(forKey: "notifyStuck") as? Bool ?? true
        stuckNotified = Self.load("stuckNotified") ?? [:]
        // "colorIcon" was the old on/off switch: on meant always; off gets the new default, automatic.
        iconColor = UserDefaults.standard.string(forKey: "iconColor").flatMap(IconColor.init)
            ?? (UserDefaults.standard.bool(forKey: "colorIcon") ? .always : .automatic)
        iconStyle = UserDefaults.standard.string(forKey: "iconStyle").flatMap(IconStyle.init) ?? .plain
        animateIcon = UserDefaults.standard.object(forKey: "animateIcon") as? Bool ?? true
        iconOnlyWhenBusy = UserDefaults.standard.bool(forKey: "iconOnlyWhenBusy")
        watchPushes = UserDefaults.standard.bool(forKey: "watchPushes")
        pushFolder = UserDefaults.standard.string(forKey: "pushFolder")
        if let cache = Self.readCache() { // last-known rows instantly, honest "Updated 2h ago" until the first poll
            projects = cache.projects.filter { p in accounts.contains { $0.id == p.accountID } }
            lastSuccessfulChecks = (cache.successfulChecks ?? [:]).filter { id, _ in accounts.contains { $0.id == id } }
            waited = Set(projects.flatMap(\.latest).filter { $0.state == .waiting }.map(\.id)) // approved while the app was closed
        }
        let center = UNUserNotificationCenter.current()
        notificationDelegate.acknowledge = { [weak self] in self?.acknowledgeFailure(projectID: $0, deployID: $1) }
        notificationDelegate.openAccount = { [weak self] in if let self { SettingsWindow.show(self, account: $0) } }
        center.delegate = notificationDelegate
        center.setNotificationCategories(DeployNotification.categories)
        // The answer is ignored here; Settings → General reads the status and says when notifications are off.
        center.requestAuthorization(options: [.alert, .sound]) { _, _ in }
        Task { [weak self] in
            while !Task.isCancelled {
                guard let self else { return }
                // Right after a push the new deploy can be on any picked project, so look at all of them.
                if inPushBurst && !anyBuilding { lastPicked = nil }
                await refresh()
                if anyBuilding { burstUntil = nil } // it showed up; the normal building cadence takes over
                let busy = anyBuilding || inPushBurst // not `overall`: an old failure elsewhere outranks building
                // No full refresh has worked yet (e.g. launched at login before Wi-Fi): retry soon.
                let offline = lastFull == nil && !errors.isEmpty
                await nap(busy ? 5 : offline ? 10 : 60)
            }
        }
        // After sleep the data is stale and the poll loop may be mid-60s; look right away.
        NSWorkspace.shared.notificationCenter.addObserver(forName: NSWorkspace.didWakeNotification, object: nil, queue: .main) { [weak self] _ in
            Task { @MainActor in
                try? await Task.sleep(for: .seconds(3)) // Wi-Fi usually needs a moment
                await self?.refresh(full: true)
            }
        }
        updatePushWatcher() // property observers don't run in init
    }

    /// Each picked project's newest tracked deploy and any older builds or approvals, ordered by severity and date.
    /// An older run still held for approval drops out once a newer commit on its branch ran that same workflow to
    /// success: GitHub keeps it waiting for up to 30 days, but what it waits to deploy already shipped.
    var rows: [Deploy] {
        projects
            .filter { selected.contains($0.id) }
            .flatMap { project in
                let deploys = tracked(project)
                // Shipped = a newer deploy on its branch has a ready run of a workflow it waits in. The newer row's own
                // state isn't enough: it merges the commit's runs, so it can be ready on CI alone or failed on CI.
                let shipped = { (i: Int, held: Deploy) in
                    let waiting = Set((held.workflows ?? []).filter { $0.state == .waiting }.map(\.name))
                    return deploys[..<i].contains { $0.branch == held.branch && ($0.workflows ?? []).contains { $0.state == .ready && waiting.contains($0.name) } }
                }
                let older = deploys.enumerated().dropFirst().filter { i, deploy in
                    deploy.state == .building || deploy.state == .waiting && !shipped(i, deploy)
                }
                return Array(deploys.prefix(1)) + older.map(\.element)
            }
            .sorted { a, b in
                let rank = { (d: Deploy) in self.needsFailureAttention(d) ? 0 : d.state == .building || d.state == .waiting ? 1 : 2 }
                return rank(a) != rank(b) ? rank(a) < rank(b) : a.createdAt > b.createdAt
            }
    }

    /// The deployments already fetched for picked projects; providers may only return a limited recent set.
    var recentFetchedRows: [Deploy] {
        projects.filter { selected.contains($0.id) }.flatMap { project in
            var seen: Set<String> = []
            return tracked(project).filter { seen.insert($0.id).inserted }
        }.sorted { $0.createdAt > $1.createdAt }
    }

    private func acknowledgement(for deploy: Deploy) -> FailureAcknowledgement? {
        guard let project = projects.first(where: { $0.id == deploy.projectID }) else { return nil }
        return FailureAcknowledgement(accountID: project.accountID, projectID: project.id, deploymentID: deploy.id,
                                      createdAt: deploy.createdAt, failureSignature: deploy.failureSignature)
    }

    func isAcknowledged(_ deploy: Deploy) -> Bool {
        guard deploy.state == .failed, let key = acknowledgement(for: deploy) else { return false }
        return acknowledgedFailures.contains(key)
    }

    func needsFailureAttention(_ deploy: Deploy) -> Bool {
        deploy.isRecentFailure && !isAcknowledged(deploy)
    }

    func toggleFailureAcknowledgement(_ deploy: Deploy) {
        guard deploy.state == .failed, let key = acknowledgement(for: deploy) else { return }
        if acknowledgedFailures.contains(key) { acknowledgedFailures.remove(key) }
        else { acknowledgedFailures.insert(key) }
        updateWobble()
    }

    /// A notification's Acknowledge button. Never un-acknowledges, unlike the menu's toggle, and does nothing
    /// for a deploy that's gone or no longer failed.
    func acknowledgeFailure(projectID: String, deployID: String) {
        guard let deploy = projects.first(where: { $0.id == projectID })?.latest.first(where: { $0.id == deployID }),
              deploy.state == .failed, let key = acknowledgement(for: deploy), !acknowledgedFailures.contains(key) else { return }
        acknowledgedFailures.insert(key)
        updateWobble()
    }

    private func tracked(_ project: Project) -> [Deploy] {
        let previews = trackPreviews && !productionOnly.contains(project.id)
        return project.latest.filter { previews || $0.isProduction }
    }

    /// Any tracked deploy of a picked project still building, top row or not. Not waiting ones: one held for approval
    /// can sit for days, and polling it every 5s would spend 720 requests an hour on nothing.
    var anyBuilding: Bool {
        projects.contains { selected.contains($0.id) && tracked($0).contains { $0.state == .building } }
    }

    var showsIcon: Bool {
        !iconOnlyWhenBusy || accounts.isEmpty || menuOpen || justLanded || monitoringDegraded || overall == .building || overall == .waiting || overall == .failed
    }

    /// nil = nothing picked.
    /// An old failure counts as settled (like a cancel), so it never turns the menu bar red.
    var overall: DeployState? { rows.map { $0.state == .failed && !needsFailureAttention($0) ? .canceled : $0.state }.max() }

    /// The app's name is a question. This is the answer.
    var headline: String { headline(at: .now) }

    func headline(at now: Date) -> String {
        let rows = rows
        let failed = rows.filter(needsFailureAttention)
        let building = rows.filter { $0.state == .building }
        let waiting = rows.filter { $0.state == .waiting }
        if let first = failed.first {
            return failed.count == 1 ? "Nope. \(first.projectName) failed." : "Nope. \(failed.count) failed."
        }
        if monitoringDegraded { return "Monitoring needs attention." }
        if !building.isEmpty {
            if !waiting.isEmpty { return "Not yet. \(building.count) building, \(waiting.count) waiting." }
            if building.count == 1, let phase = buildPhase(building[0], at: now) {
                return "Not yet. 1 building, \(BuildEstimate.headlineText(phase))."
            }
            return "Not yet. \(building.count) building."
        }
        if let first = waiting.first {
            return waiting.count == 1 ? "Not yet. \(first.projectName) is waiting to deploy." : "Not yet. \(waiting.count) waiting to deploy."
        }
        return rows.isEmpty ? "Nothing picked." : "Yep. All deployed."
    }

    /// The project's usual build time, once it has 3 finished builds (see BuildEstimate).
    func typicalBuildTime(_ projectID: String) -> TimeInterval? {
        BuildEstimate.typical(buildSamples[projectID] ?? [])
    }

    /// The "~40s left" for a building deploy, counted from when it resumed if it waited for approval first.
    func buildPhase(_ deploy: Deploy, at now: Date) -> BuildEstimate.Phase? {
        BuildEstimate.phase(deploy, typical: typicalBuildTime(deploy.projectID), at: now, resumedAt: resumedAt[deploy.id])
    }

    /// Notes deploys that wait for approval and when they go back to building. Run before learning build times.
    private func trackWaits(at now: Date = .now) {
        let deploys = projects.flatMap(\.latest)
        for deploy in deploys {
            if deploy.state == .waiting {
                waited.insert(deploy.id)
                resumedAt[deploy.id] = nil // a second environment can pause it again
            } else if deploy.state == .building, waited.contains(deploy.id), resumedAt[deploy.id] == nil {
                resumedAt[deploy.id] = now
            }
        }
        // Forget deploys that fell out of view; while one is in view, `waited` keeps its finish out of the samples.
        let ids = Set(deploys.map(\.id))
        waited.formIntersection(ids)
        resumedAt = resumedAt.filter { ids.contains($0.key) }
    }

    /// Remembers this poll's finished build times for picked projects. A deploy that waited for approval is skipped:
    /// its duration counts the wait.
    private func learnBuildTimes() {
        var samples = buildSamples
        for project in projects where selected.contains(project.id) {
            let merged = BuildEstimate.merge(samples[project.id] ?? [], project.latest.filter { !waited.contains($0.id) })
            samples[project.id] = merged.isEmpty ? nil : merged
        }
        if samples != buildSamples { buildSamples = samples }
    }

    /// Full = every team of every account: at launch, when Settings opens, every 10 minutes, and after any failure.
    /// Otherwise only teams with picked projects, and on fast 5s "something is building" ticks only teams whose
    /// picked project is building. Keeps 18 Cloudflare accounts well under the 1,200 requests / 5 min limit.
    /// The menu's Refresh / ⌘R: always asks every picked team, never the 5s "only what's building" pass.
    private var inPushBurst: Bool { burstUntil.map { $0 > .now } ?? false }

    /// The poll loop's sleep, which `wakePolling()` cuts short (menu opened, push noticed).
    private func nap(_ seconds: Double) async {
        let task = Task { _ = try? await Task.sleep(for: .seconds(seconds)) }
        napTask = task
        await task.value
    }

    private func wakePolling() { napTask?.cancel() }

    /// Opening the menu shows current data: if it's more than a few seconds old, look now at every picked project.
    private func menuDidOpen() {
        Analytics.shared.capture(.menuOpened)
        guard !refreshing, lastAttempt.map({ Date.now.timeIntervalSince($0) > 10 }) ?? true else { return }
        lastPicked = nil
        wakePolling()
    }

    private func noticedPush() {
        burstUntil = .now.addingTimeInterval(60)
        wakePolling()
    }

    private func updatePushWatcher() {
        pushWatcher?.stop()
        pushWatcher = nil
        guard watchPushes, let pushFolder, FileManager.default.fileExists(atPath: pushFolder) else { return }
        pushWatcher = PushWatcher(folder: pushFolder) { [weak self] in self?.noticedPush() }
    }

    func refreshNow() async {
        Analytics.shared.capture(.refreshRequested)
        lastPicked = nil
        await refresh(full: true)
    }

    func refresh(full: Bool = false) async {
        guard !refreshing else {
            if full { lastFull = nil } // make the next tick a full one instead of dropping the request
            return
        }
        refreshing = true
        defer { refreshing = false }
        let full = full || lastFull.map { Date.now.timeIntervalSince($0) > 600 } ?? true
        let quick = !full && (lastPicked.map { Date.now.timeIntervalSince($0) < 55 } ?? false)
        var all: [Project] = []
        // "account:project" a provider returned this pass, not carried from the last one, the disk cache or a failed team.
        // Keyed by account too: two tokens can see one project, and the dedupe may keep the other account's stale copy.
        var fresh: Set<String> = []
        var anyThrew = false
        let snapshot = accounts
        let versions = credentialVersions
        for account in snapshot {
            let mine = projects.filter { $0.accountID == account.id }
            let picked = mine.filter { selected.contains($0.id) }
            let polled = quick ? picked.filter { tracked($0).contains { $0.state == .building } } : picked
            let teams: Set<String>? = full ? nil : Set(polled.map(\.teamID))
            if (backoff[account.id] ?? .distantPast) > .now {
                anyThrew = true
                all += mine
                continue
            }
            if teams?.isEmpty == true {
                all += mine
                continue
            }
            guard let token = Keychain.get(account.id) else {
                let message = "Token missing from Keychain. Replace it in Settings."
                accountErrors[account.id] = message
                errors[account.id] = message
                all += mine
                continue // permanent; retrying every 10s wouldn't help
            }
            do {
                let client = account.provider.client(token: token)
                var result = try await client
                    .projects(account: account, teams: teams ?? Set(picked.map(\.teamID)), discover: teams == nil)
                guard accounts.contains(where: { $0.id == account.id }), credentialVersions[account.id, default: 0] == versions[account.id, default: 0] else {
                    anyThrew = true
                    continue
                }
                if full && !result.rateLimited {
                    let picked = await autoPick(result.projects, account: account, client: client, version: versions[account.id, default: 0])
                    guard accounts.contains(where: { $0.id == account.id }), credentialVersions[account.id, default: 0] == versions[account.id, default: 0] else {
                        anyThrew = true
                        continue
                    }
                    result.projects = picked.projects
                    result.unreachable += picked.unreachable
                    result.rateLimited = picked.rateLimited
                }
                if result.rateLimited {
                    backoff[account.id] = .now.addingTimeInterval(60)
                    accountErrors[account.id] = "Rate limited. Waiting to retry."
                    anyThrew = true
                    lastFull = nil
                }
                let failed = Set(result.unreachable.map(\.id))
                all += result.projects
                fresh.formUnion(result.projects.filter { !failed.contains($0.teamID) }.map { "\(account.id):\($0.id)" })
                if result.rateLimited { all += mine }
                // Last known for teams we didn't ask or that blipped; the dedupe below keeps fresh copies first.
                all += mine.filter { p in failed.contains(p.teamID) || (teams.map { !$0.contains(p.teamID) } ?? false) }
                let carried = (fullUnreachable[account.id] ?? []).filter { t in teams.map { !$0.contains(t.id) } ?? false }
                fullUnreachable[account.id] = Array(Set(result.unreachable + carried))
                if full && !result.rateLimited { accountErrors[account.id] = nil }
                errors[account.id] = accountErrors[account.id] ?? Self.unreachableMessage(fullUnreachable[account.id] ?? [])
                    ?? (result.rateLimited ? "Rate limited. Waiting to retry." : nil)
                if full && !result.rateLimited && errors[account.id] == nil { lastSuccessfulChecks[account.id] = .now }
            } catch {
                guard accounts.contains(where: { $0.id == account.id }), credentialVersions[account.id, default: 0] == versions[account.id, default: 0] else {
                    anyThrew = true
                    continue
                }
                let message = (error as? AppError)?.message(tokenExpires: account.tokenExpires) ?? error.localizedDescription
                accountErrors[account.id] = message
                errors[account.id] = message
                all += mine // keep last known
                // Only blips force a full retry. A revoked token would otherwise make every account refresh every 10s.
                if !((error as? AppError)?.isAuth ?? false) { anyThrew = true }
                if (error as? AppError)?.isRateLimit == true { backoff[account.id] = .now.addingTimeInterval(60) }
                if !((error as? AppError)?.isAuth ?? false) { lastFull = nil }
            }
        }
        // An account added mid-refresh keeps the projects addAccount loaded; one removed mid-refresh stays gone.
        let changed = Set(snapshot.filter { credentialVersions[$0.id, default: 0] != versions[$0.id, default: 0] }.map(\.id))
        all.removeAll { changed.contains($0.accountID) }
        all += projects.filter { p in changed.contains(p.accountID) || !snapshot.contains { $0.id == p.accountID } }
        if !changed.isEmpty { anyThrew = true; lastFull = nil }
        let live = Set(accounts.map(\.id))
        var ids = Set<String>()
        projects = all.filter { live.contains($0.accountID) && ids.insert($0.id).inserted } // two tokens can see the same team
        let active = projects.flatMap { project in
            project.latest.filter { $0.state != .failed }.map { (project.accountID, project.id, $0.id) }
        }
        let remainingAcknowledgements = acknowledgedFailures.filter { key in
            !active.contains { $0.0 == key.accountID && $0.1 == key.projectID && $0.2 == key.deploymentID }
        }
        if remainingAcknowledgements != acknowledgedFailures { acknowledgedFailures = remainingAcknowledgements }
        errors = errors.filter { live.contains($0.key) }
        lastSuccessfulChecks = lastSuccessfulChecks.filter { live.contains($0.key) }
        lastAttempt = .now
        if full && !anyThrew { lastFull = .now } // after a failure, retry everything next tick
        if full && !anyThrew && known == nil { known = Set(projects.map(\.id)) } // first run of auto-pick: picks nothing
        if !quick { lastPicked = .now }
        trackWaits()
        learnBuildTimes()
        Self.writeCache(projects, successfulChecks: lastSuccessfulChecks)
        notifyFinished()
        checkStuck(fresh: fresh)
        updateWobble()
        if full { Task { await checkTokens() } }
    }

    /// Picks projects that appeared since the last full refresh. Vercel and Cloudflare: right away. GitHub: once the
    /// repo has a workflow run, since a token sees every repo and discovery doesn't fetch runs; so new repos get one
    /// runs call per full refresh until they have one, or until they've gone two weeks without a push.
    private func autoPick(_ fetched: [Project], account: Account, client: any ProviderClient, version: Int) async -> (projects: [Project], unreachable: [TeamRef], rateLimited: Bool) {
        guard known != nil else { return (fetched, [], false) } // refresh() records the first full pass across all accounts
        let cutoff = Date.now.addingTimeInterval(-14 * 86_400)
        // Old activity means it isn't new to you, just new to us (a team the token couldn't read before).
        let new = fetched.filter { !known!.contains($0.id) && ($0.lastActive ?? .distantFuture) > cutoff }
        let older = fetched.filter { ($0.lastActive ?? .distantFuture) <= cutoff }.map(\.id)
        guard account.provider == .github else {
            known!.formUnion(older)
            known!.formUnion(new.map(\.id))
            selected.formUnion(new.map(\.id))
            return (fetched, [], false)
        }
        let unpolled = new.filter { $0.latest.isEmpty }
        var polled: (projects: [Project], unreachable: [TeamRef], rateLimited: Bool) = ([], [], false)
        if !unpolled.isEmpty {
            do {
                polled = try await client.projects(account: account, teams: Set(unpolled.map(\.teamID)), discover: false)
            } catch {
                polled.unreachable = unpolled.map { TeamRef(id: $0.teamID, name: $0.name) }
                polled.rateLimited = (error as? AppError)?.isRateLimit == true
            }
        }
        guard accounts.contains(where: { $0.id == account.id }), credentialVersions[account.id, default: 0] == version else { return (fetched, [], false) }
        known!.formUnion(older)
        var withRuns = Dictionary(polled.projects.filter { !$0.latest.isEmpty }.map { ($0.id, $0) }, uniquingKeysWith: { a, _ in a })
        for p in new where !p.latest.isEmpty { withRuns[p.id] = p }
        known!.formUnion(withRuns.keys)
        selected.formUnion(withRuns.keys)
        let projects = fetched.map { p in
            guard var runs = withRuns[p.id] else { return p }
            runs.activity = p.activity // the stub used for polling has no pushed_at
            return runs
        }
        return (projects, polled.unreachable, polled.rateLimited)
    }

    func replaceToken(for account: Account, token: String) async throws {
        guard accounts.contains(where: { $0.id == account.id }) else { throw AppError.accountRemoved }
        let version = credentialVersions[account.id, default: 0]
        let teams = Set(projects.filter { $0.accountID == account.id && selected.contains($0.id) }.map(\.teamID))
        let result = try await account.provider.client(token: token).projects(account: account, teams: teams, discover: true)
        guard accounts.contains(where: { $0.id == account.id }), credentialVersions[account.id, default: 0] == version else { throw AppError.accountRemoved }
        guard result.unreachable.isEmpty && !result.rateLimited else { throw AppError.incompleteValidation }
        guard Keychain.set(token, for: account.id) else { throw AppError.keychain }
        credentialVersions[account.id, default: 0] += 1
        if let i = accounts.firstIndex(where: { $0.id == account.id }) { // the full refresh below reads the new one's
            accounts[i].tokenExpires = nil
            accounts[i].tokenChecked = nil
        }
        backoff[account.id] = nil
        accountErrors[account.id] = nil
        fullUnreachable[account.id] = nil
        errors[account.id] = nil
        lastFull = nil
        lastPicked = nil
        wakePolling()
        Task { await refresh(full: true) }
    }

    private static func unreachableMessage(_ teams: [TeamRef]) -> String? {
        let names = teams.map(\.name).sorted()
        if names.isEmpty { return nil }
        return names.count <= 3
            ? "Can't read \(names.joined(separator: ", ")) right now."
            : "Can't read \(names.count) teams or accounts. Check the token's permissions."
    }

    @discardableResult
    func addAccount(provider: Provider, label: String, token: String) async throws -> Account {
        Analytics.shared.capture(.accountConnectionStarted(provider))
        var connected = false
        defer {
            if !connected { Analytics.shared.capture(.accountConnectionFailed(provider)) }
        }
        let client = provider.client(token: token)
        let label = label.isEmpty ? ((try? await client.suggestedLabel()) ?? provider.name) : label
        let account = Account(label: label, provider: provider)
        let result = try await client.projects(account: account, teams: [], discover: true) // validates the token
        let fetched = result.projects
        guard Keychain.set(token, for: account.id) else { throw AppError.keychain }
        accounts.append(account)
        fullUnreachable[account.id] = result.unreachable
        if result.rateLimited {
            backoff[account.id] = .now.addingTimeInterval(60)
            accountErrors[account.id] = "Rate limited. Waiting to retry."
            lastFull = nil
        }
        errors[account.id] = Self.unreachableMessage(result.unreachable)
            ?? (result.rateLimited ? "Rate limited. Waiting to retry." : nil)
        let cutoff = Date.now.addingTimeInterval(-14 * 86_400)
        let recent = fetched
            .filter { ($0.lastActive ?? .distantPast) > cutoff }
            .sorted { ($0.lastActive ?? .distantPast) > ($1.lastActive ?? .distantPast) }
        // A GitHub token can see hundreds of repos, most without Actions; start with the 10 busiest.
        selected.formUnion(recent.prefix(provider == .github ? 10 : .max).map(\.id))
        known?.formUnion(fetched.map(\.id)) // the 14-day picks above are its first pass; the rest stay as you leave them
        projects += fetched.filter { p in !projects.contains { $0.id == p.id } }
        updateWobble()
        if provider == .github { // discovery has no runs; fetch them for the picks with a real (non-quick) pass
            lastPicked = nil
            Task { await refresh() }
        }
        Task { await checkTokens() }
        connected = true
        Analytics.shared.capture(.accountConnected(provider))
        return account
    }

    func removeAccount(_ account: Account) {
        Analytics.shared.capture(.accountRemoved(account.provider))
        Keychain.delete(account.id)
        backoff[account.id] = nil
        fullUnreachable[account.id] = nil
        accountErrors[account.id] = nil
        lastSuccessfulChecks[account.id] = nil
        accounts.removeAll { $0.id == account.id }
        acknowledgedFailures = acknowledgedFailures.filter { $0.accountID != account.id }
        // Picks stay: another token may see the same team. Unfetched ids are ignored by `rows`.
        let gone = Set(projects.filter { $0.accountID == account.id }.map(\.id))
        buildSamples = buildSamples.filter { !gone.contains($0.key) } // their ids name repos and Workers
        let goneDeploys = Set(projects.filter { $0.accountID == account.id }.flatMap(\.latest).map(\.id))
        stuckNotified = stuckNotified.filter { !goneDeploys.contains($0.key) } // GitHub's ids name the repo too
        projects.removeAll { $0.accountID == account.id }
        Self.writeCache(projects, successfulChecks: lastSuccessfulChecks) // its names and commits leave the disk now, not at the next poll
        errors[account.id] = nil
        updateWobble()
    }

    func rename(_ id: UUID, to label: String) {
        guard let i = accounts.firstIndex(where: { $0.id == id }) else { return }
        accounts[i].label = label
    }

    /// Never leave an account nameless.
    func finishRename(_ id: UUID) {
        guard let i = accounts.firstIndex(where: { $0.id == id }) else { return }
        let trimmed = accounts[i].label.trimmingCharacters(in: .whitespacesAndNewlines)
        accounts[i].label = trimmed.isEmpty ? accounts[i].provider.name : trimmed
    }

    func toggleWatch(_ deployID: String) {
        if watched.remove(deployID) == nil { watched.insert(deployID) }
        Analytics.shared.capture(.deploymentWatchChanged(watched.contains(deployID)))
    }

    func toggleProductionOnly(_ projectID: String) {
        if productionOnly.remove(projectID) == nil { productionOnly.insert(projectID) }
        Analytics.shared.capture(.settingChanged(.productionOnly, productionOnly.contains(projectID)))
        updateWobble()
    }

    func untrack(_ projectID: String) {
        selected.remove(projectID)
        Analytics.shared.capture(.projectsChanged)
        updateWobble()
    }

    // MARK: - Menu bar wobble

    private func updateWobble() {
        let now = overall
        let reduceMotion = NSWorkspace.shared.accessibilityDisplayShouldReduceMotion || !animateIcon
        // Morph only when a build really landed, not when the building project was untracked or filtered out.
        // Waiting shows the building symbol too, so one approved and finished between polls morphs the same way.
        if lastOverall == .building || lastOverall == .waiting, justFinished, now == .ready || now == .failed, let now {
            freshTask?.cancel()
            freshLanding = true
            freshTask = Task { [weak self] in
                try? await Task.sleep(for: .seconds(300))
                if !Task.isCancelled { self?.freshLanding = false }
            }
            morphTask?.cancel()
            morphTask = Task { [weak self] in
                self?.justLanded = true
                defer { self?.justLanded = false }
                if !reduceMotion {
                    for frame in 0..<Glyph.morphFrames {
                        guard !Task.isCancelled else { return } // a new build started mid-morph
                        self?.morph = (now, frame)
                        try? await Task.sleep(for: .milliseconds(45))
                    }
                    self?.morph = nil
                }
                try? await Task.sleep(for: .seconds(10)) // a hidden-when-idle icon stays long enough to be seen
            }
        } else if now == .building {
            morphTask?.cancel()
            morph = nil
        }
        lastOverall = now
        justFinished = false
        let wobble = now == .building && !reduceMotion
        if wobble, wobbleTask == nil {
            wobbleTask = Task { [weak self] in
                while !Task.isCancelled {
                    try? await Task.sleep(for: .milliseconds(120))
                    guard let self else { return }
                    wobbleFrame = (wobbleFrame + 1) % Glyph.wobbleFrames
                }
            }
        } else if !wobble {
            wobbleTask?.cancel()
            wobbleTask = nil
            wobbleFrame = 0
        }
    }

    // MARK: - Notifications

    /// Watched: always. Failed and production-ready: per the General toggles. Looks at every tracked deploy, not just
    /// each project's top row, so a deploy pushed down by a newer one still reports its finish.
    /// Waiting for approval isn't a finish: a watch stays on, and a deploy you can approve asks once as it starts waiting.
    private func notifyFinished() {
        var nowSeen: [String: DeployState] = [:]
        var nowProjects: Set<String> = []
        // A project only counts as known once its deploys were fetched; a just-picked GitHub repo has none yet,
        // and its 20 old runs arriving next pass must not look like 20 fresh finishes.
        for project in projects where selected.contains(project.id) && !project.latest.isEmpty {
            nowProjects.insert(project.id)
            for deploy in tracked(project) {
                nowSeen[deploy.id] = deploy.state
                // Brand new on a project we already knew (built between polls). It also has to be recent: an old
                // deploy that drops out of a provider's list and comes back (the Worker script row when a preview build
                // starts, a Pages or Vercel rollback) isn't a finish.
                // ponytail: 5 min slack covers poll gaps and server clock skew; widen if real finishes get missed.
                let isNew = seen[deploy.id] == nil && seenProjects.contains(project.id)
                    && deploy.createdAt > (lastNotifyPass ?? .distantPast).addingTimeInterval(-300)
                if deploy.state == .waiting {
                    // Asks once per pause: seen waiting last pass means already asked (or waiting since launch). Any
                    // other known state counts as starting to wait, like a re-run of a deploy that shipped.
                    if notifyApproval, deploy.canApprove == true, seen[deploy.id].map({ $0 != .waiting }) ?? isNew { post(deploy) }
                    continue
                }
                guard deploy.state != .building else { continue }
                // Its "taking longer than usual" banner is old news once it stops building, canceled included.
                if stuckNotified[deploy.id] != nil, seen[deploy.id] == .building || seen[deploy.id] == .waiting || watched.contains(deploy.id) {
                    UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: ["stuck-\(deploy.id)"])
                }
                if deploy.state == .canceled { // ignored, like SCOPE says; just drop any watch
                    watched.remove(deploy.id)
                    continue
                }
                // Was building or waiting last pass, or is brand new. Watched deploys were building by definition;
                // survives a forgetSeen() mid-build.
                let finished = watched.contains(deploy.id) || seen[deploy.id] == .building || seen[deploy.id] == .waiting || isNew
                guard finished else { continue }
                justFinished = true
                let wasWatched = watched.remove(deploy.id) != nil
                if wasWatched || (deploy.state == .failed && notifyFailed) || (deploy.state == .ready && deploy.isProduction && notifyReady) {
                    post(deploy)
                }
            }
        }
        seen = nowSeen
        seenProjects = nowProjects
        lastNotifyPass = .now
        watched.formIntersection(nowSeen.keys) // drop watches on deploys that fell out of view
    }

    /// One notification per build that's stuck (BuildEstimate.stuck), watched or not. Only for projects a provider
    /// returned this pass: a build the disk cache or an unreadable account still calls building says nothing about now.
    /// A finish still notifies as usual.
    private func checkStuck(fresh: Set<String>, at now: Date = .now) {
        // ponytail: 7 days outlasts any build a provider keeps running; ids are unique per deploy, so age is the only limit.
        var notified = stuckNotified.filter { now.timeIntervalSince($0.value) < 7 * 86_400 }
        if notifyStuck {
            for project in projects where selected.contains(project.id) && fresh.contains("\(project.accountID):\(project.id)") {
                for deploy in tracked(project) where notified[deploy.id] == nil {
                    guard let stuck = BuildEstimate.stuck(deploy, typical: typicalBuildTime(project.id), at: now,
                                                          resumedAt: resumedAt[deploy.id]) else { continue }
                    notified[deploy.id] = now
                    postStuck(deploy, stuck)
                }
            }
        }
        if notified != stuckNotified { stuckNotified = notified }
    }

    private func postStuck(_ deploy: Deploy, _ stuck: BuildEstimate.Stuck) {
        let content = UNMutableNotificationContent()
        content.title = "\(deploy.projectName) is taking longer than usual"
        content.body = [stuck.text, DeployNotification.about(deploy)].filter { !$0.isEmpty }.joined(separator: "\n")
        content.threadIdentifier = deploy.projectID
        content.userInfo = DeployNotification.userInfo(for: deploy) // clicking opens the deploy; no buttons
        // Its own id: the finish posts under the deploy's id and shouldn't replace or be replaced by this.
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: "stuck-\(deploy.id)", content: content, trigger: nil))
    }

    /// Settings changes swap which deploys are tracked; don't notify about the swap.
    private func forgetSeen() {
        seen = [:]
        seenProjects = []
    }

    // MARK: - Token expiry (docs/token-expiry.md)

    /// Reads when each token expires, then notifies about any that expire within 7 days. After every full refresh and
    /// a new account; Vercel and Cloudflare are asked at most every 12 hours, GitHub's comes from calls already made.
    /// A failed read keeps what was known and never shows an error.
    func checkTokens(now: Date = .now) async {
        for account in accounts where TokenExpiry.due(account, now: now) && (backoff[account.id] ?? .distantPast) <= now {
            // The loop walks a copy taken at the start; a pass running meanwhile may have stamped this one already.
            guard let live = accounts.firstIndex(where: { $0.id == account.id }), TokenExpiry.due(accounts[live], now: now),
                  let token = Keychain.get(account.id) else { continue }
            let version = credentialVersions[account.id, default: 0]
            // Stamped before asking, so a second pass running meanwhile doesn't ask again.
            if account.provider != .github { accounts[live].tokenChecked = now }
            let teams = Array(Set(projects.filter { $0.accountID == account.id }.map(\.teamID))).sorted()
            let read = await account.provider.client(token: token).tokenExpiry(teams: teams)
            guard credentialVersions[account.id, default: 0] == version, let i = accounts.firstIndex(where: { $0.id == account.id }),
                  let read, read != accounts[i].tokenExpires else { continue }
            accounts[i].tokenExpires = read
        }
        notifyExpiring(now: now)
    }

    /// Once per token and expiry date, as it comes within 7 days. Kept on the account, so a relaunch stays quiet.
    private func notifyExpiring(now: Date) {
        guard notifyTokenExpiry else { return }
        for account in accounts {
            guard let expires = account.tokenExpires, TokenExpiry.isSoon(expires, now: now), account.expiryNotified != expires,
                  let i = accounts.firstIndex(where: { $0.id == account.id }) else { continue }
            accounts[i].expiryNotified = expires
            postTokenExpiry(account, expires: expires, now: now)
        }
    }

    private func postTokenExpiry(_ account: Account, expires: Date, now: Date) {
        let content = UNMutableNotificationContent()
        content.title = "\(account.label) token expires \(TokenExpiry.relative(expires, now: now))"
        content.body = "Replace it in Settings."
        content.userInfo = ["accountID": account.id.uuidString]
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: "token-expiry-\(account.id)", content: content, trigger: nil))
    }

    private func post(_ deploy: Deploy) {
        let content = UNMutableNotificationContent()
        content.title = deploy.projectName
        // The menu's voice ("Yep. All deployed."): a light touch on good news, the next step on bad news.
        content.subtitle = deploy.state == .failed ? "Build failed. Click to see why."
            : deploy.state == .waiting ? "Waiting for your approval." : "Yep, it's live."
        let place = DeployNotification.place(deploy)
        let about = DeployNotification.about(deploy)
        // Why it failed comes first, so the notification alone says what broke.
        let why = deploy.state == .failed ? deploy.failureDetail?.nilIfEmpty : nil
        content.body = deploy.state == .waiting ? deploy.waitingDetail ?? place
            : why.map { [$0, about].filter { !$0.isEmpty }.joined(separator: "\n") } ?? about
        content.threadIdentifier = deploy.projectID // a busy project's deploys stack together in Notification Center
        content.userInfo = DeployNotification.userInfo(for: deploy)
        if let category = DeployNotification.category(for: deploy) { content.categoryIdentifier = category }
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: deploy.id, content: content, trigger: nil))
    }

    // MARK: - Persistence (no secrets here, tokens are in Keychain)

    private struct Cache: Codable {
        let savedAt: Date
        let projects: [Project]
        var successfulChecks: [UUID: Date]?
    }

    private static let cacheURL = URL.applicationSupportDirectory.appending(path: "DeployedYet/projects.json")

    private static func readCache() -> Cache? {
        (try? Data(contentsOf: cacheURL)).flatMap { try? JSONDecoder().decode(Cache.self, from: $0) }
    }

    // ponytail: rewrites the whole file each poll (~200KB for 500 projects). Diff or debounce if that ever shows up.
    private static func writeCache(_ projects: [Project], successfulChecks: [UUID: Date]) {
        guard let data = try? JSONEncoder().encode(Cache(savedAt: .now, projects: projects, successfulChecks: successfulChecks)) else { return }
        try? FileManager.default.createDirectory(at: cacheURL.deletingLastPathComponent(), withIntermediateDirectories: true)
        try? data.write(to: cacheURL, options: .atomic)
    }

    private func save<T: Encodable>(_ value: T, _ key: String) {
        UserDefaults.standard.set(try? JSONEncoder().encode(value), forKey: key)
    }

    private static func load<T: Decodable>(_ key: String) -> T? {
        UserDefaults.standard.data(forKey: key).flatMap { try? JSONDecoder().decode(T.self, from: $0) }
    }
}

/// What a deploy notification carries and what its buttons do. Pure, so app/Tests/notification-actions-proof.py
/// can check it without posting anything.
enum DeployNotification {
    static let failedCategory = "deploy.failed"
    static let liveCategory = "deploy.live"
    static let acknowledgeAction = "acknowledge"
    static let openSiteAction = "openSite"

    static var categories: Set<UNNotificationCategory> {
        [UNNotificationCategory(identifier: failedCategory,
                                actions: [UNNotificationAction(identifier: acknowledgeAction, title: "Acknowledge")],
                                intentIdentifiers: []),
         UNNotificationCategory(identifier: liveCategory,
                                actions: [UNNotificationAction(identifier: openSiteAction, title: "Open Site")],
                                intentIdentifiers: [])]
    }

    /// Failed: Acknowledge. Live with a web address: Open Site. Anything else gets no buttons.
    static func category(for deploy: Deploy) -> String? {
        switch deploy.state {
        case .failed: failedCategory
        case .ready where deploy.siteURL?.scheme == "https": liveCategory
        default: nil
        }
    }

    /// "main · production". GitHub runs have no preview/production target, only branches, so only the others name it.
    static func place(_ deploy: Deploy) -> String {
        let target = deploy.provider == .github ? nil : deploy.isProduction ? "production" : "preview"
        return [deploy.branch, target].compactMap { $0 }.joined(separator: " · ")
    }

    /// The commit subject when there is one; wrangler and manual redeploys have none, so where it went instead.
    static func about(_ deploy: Deploy) -> String {
        let subject = deploy.message?.components(separatedBy: .newlines).first?.trimmingCharacters(in: .whitespaces) ?? ""
        return subject.isEmpty ? place(deploy) : subject
    }

    static func userInfo(for deploy: Deploy) -> [String: String] {
        var info = ["projectID": deploy.projectID, "deployID": deploy.id]
        if let url = deploy.url { info["url"] = url.absoluteString }
        if let site = deploy.siteURL { info["siteURL"] = site.absoluteString }
        return info
    }

    enum Response: Equatable {
        case open(URL)
        case acknowledge(projectID: String, deployID: String)
        /// A token expiry notification: Settings, on that account.
        case openAccount(UUID)
    }

    /// nil: nothing to do. The banner itself opens the deploy page, as it always has.
    static func response(action: String, userInfo: [AnyHashable: Any]) -> Response? {
        // URLs come from API data: only ever hand the browser a web page, never a file:// or app scheme.
        func https(_ key: String) -> URL? {
            (userInfo[key] as? String).flatMap(URL.init(string:)).flatMap { $0.scheme == "https" ? $0 : nil }
        }
        switch action {
        case UNNotificationDefaultActionIdentifier:
            if let account = (userInfo["accountID"] as? String).flatMap(UUID.init(uuidString:)) { return .openAccount(account) }
            return https("url").map(Response.open)
        case openSiteAction: return https("siteURL").map(Response.open)
        case acknowledgeAction:
            guard let project = userInfo["projectID"] as? String, let deploy = userInfo["deployID"] as? String else { return nil }
            return .acknowledge(projectID: project, deployID: deploy)
        default: return nil
        }
    }
}

/// Clicking a notification opens the deploy; its buttons acknowledge a failure or open the live site.
/// Banners show even while the menu is open.
private final class NotificationDelegate: NSObject, UNUserNotificationCenterDelegate {
    /// Set by Store once it exists. @MainActor, so calling it hops to where Store lives.
    var acknowledge: (@MainActor (_ projectID: String, _ deployID: String) -> Void)?
    var openAccount: (@MainActor (UUID) -> Void)?

    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification) async -> UNNotificationPresentationOptions {
        [.banner, .sound]
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse) async {
        switch DeployNotification.response(action: response.actionIdentifier, userInfo: response.notification.request.content.userInfo) {
        case .open(let url): NSWorkspace.shared.open(url)
        case .acknowledge(let project, let deploy): await acknowledge?(project, deploy)
        case .openAccount(let id): await openAccount?(id)
        case nil: break
        }
    }
}
