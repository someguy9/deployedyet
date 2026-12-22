#!/usr/bin/env python3
"""Compile the real build-estimate code (BuildEstimate in Models.swift, the Store methods that learn, forget and
use it) with synthetic, in-memory fixtures and check every rule.

Never constructs the real Store, reads user defaults or Keychain, or contacts a provider.
DEPLOYEDYET_SOURCES points at another Sources folder, e.g. main's, to show the checks fail there.
"""
from pathlib import Path
import os
import subprocess
import tempfile

root = Path(os.environ.get('DEPLOYEDYET_SOURCES') or Path(__file__).resolve().parents[2] / 'app/Sources')
source = (root / 'Store.swift').read_text()

def extract(start, text=source):
    pos = text.index(start)
    brace = text.index('{', pos)
    depth, end = 1, brace + 1
    while depth:
        depth += (text[end] == '{') - (text[end] == '}')
        end += 1
    return text[pos:end]

methods = '\n'.join(extract(name) for name in [
    'var selected: Set<String>', 'private var buildSamples', 'var rows: [Deploy]', 'func needsFailureAttention(', 'private func tracked(',
    'var headline: String', 'func headline(at now: Date)', 'func typicalBuildTime(', 'func buildPhase(', 'private func learnBuildTimes(',
    'func removeAccount(',
]).replace('private ', '') # main reads these from outside
fixture = r'''
import SwiftUI

enum Keychain { static func delete(_ id: UUID) {} }
final class Analytics {
    enum Event { case accountRemoved(Provider) }
    static let shared = Analytics()
    func capture(_ event: Event) {}
}
struct Ack: Hashable { let accountID: UUID }

final class FixtureStore {
    var projects: [Project] = []
    var productionOnly: Set<String> = []
    var trackPreviews = true
    var monitoringDegraded = false
    var accounts: [Account] = []
    var acknowledgedFailures: Set<Ack> = []
    var backoff: [UUID: Date] = [:], fullUnreachable: [UUID: [String]] = [:], accountErrors: [UUID: String] = [:]
    var lastSuccessfulChecks: [UUID: Date] = [:], errors: [UUID: String] = [:]
    var saved: [String] = []
    var waited: Set<String> = []
    var resumedAt: [String: Date] = [:]
    var stuckNotified: [String: Date] = [:]
    func save<T>(_ value: T, _ key: String) { saved.append(key) }
    func isAcknowledged(_ deploy: Deploy) -> Bool { false }
    func updateWobble() {}
    static func writeCache(_ projects: [Project], successfulChecks: [UUID: Date]) {}
    init() { selected = []; buildSamples = [:] }
    METHODS
}

@main struct Proof {
    static func main() {
        let now = Date()
        func check(_ ok: @autoclosure () -> Bool, _ message: String) { if !ok() { print("FAIL \(message)"); exit(1) }; print("PASS \(message)") }
        func deploy(_ id: String, _ state: DeployState = .ready, project: String = "p", minutesAgo: Double = 60, startedAgo: Double? = nil,
                    duration: TimeInterval? = 60, manual: Bool = false) -> Deploy {
            var d = Deploy(id: id, provider: .cloudflare, projectID: project, projectName: project, accountLabel: "fixture", team: "team",
                           state: state, isProduction: true, branch: "main", message: nil,
                           createdAt: now.addingTimeInterval(-minutesAgo * 60),
                           startedAt: now.addingTimeInterval(-(startedAgo ?? minutesAgo * 60)),
                           duration: duration, url: nil, siteURL: nil, projectURL: nil)
            d.isManual = manual
            return d
        }
        func sample(_ id: String, _ duration: TimeInterval, minutesAgo: Double) -> BuildEstimate.Sample {
            BuildEstimate.Sample(id: id, createdAt: now.addingTimeInterval(-minutesAgo * 60), duration: duration)
        }

        // Median, only from 3 samples.
        check(BuildEstimate.typical([]) == nil, "no samples: no estimate")
        check(BuildEstimate.typical([sample("a", 60, minutesAgo: 1), sample("b", 90, minutesAgo: 2)]) == nil, "2 samples: no estimate")
        check(BuildEstimate.typical([sample("a", 60, minutesAgo: 1), sample("b", 300, minutesAgo: 2), sample("c", 90, minutesAgo: 3)]) == 90,
              "3 samples: the median, not the mean")
        check(BuildEstimate.typical([60, 80, 100, 400].enumerated().map { sample("s\($0.offset)", $0.element, minutesAgo: Double($0.offset)) }) == 90,
              "even count: mean of the middle two")

        // What counts as a sample.
        let mixed = [deploy("ok", duration: 50), deploy("manual", duration: 50, manual: true), deploy("failed", .failed, duration: 50),
                     deploy("canceled", .canceled, duration: 50), deploy("building", .building, duration: nil),
                     deploy("missing", duration: nil), deploy("zero", duration: 0), deploy("negative", duration: -5)]
        check(BuildEstimate.merge([], mixed).map(\.id) == ["ok"], "manual, failed, canceled, building and missing/non-positive durations are excluded")
        let remembered = [sample("ok", 50, minutesAgo: 60), sample("old", 70, minutesAgo: 600), sample("bad", 0, minutesAgo: 700)]
        let merged = BuildEstimate.merge(remembered, [deploy("ok", duration: 50), deploy("new", minutesAgo: 1, duration: 80)])
        check(merged.map(\.id) == ["new", "ok", "old"], "persisted samples merge with fetched ones, deduped by id, newest first")
        check(BuildEstimate.typical(merged) == 70, "merged history gives an estimate once it reaches 3")
        let many = (0..<14).map { deploy("d\($0)", minutesAgo: Double($0), duration: Double(30 + $0)) }
        let capped = BuildEstimate.merge([], many.shuffled())
        check(capped.count == 10 && capped.map(\.id) == (0..<10).map { "d\($0)" }, "keeps the newest 10 by createdAt")

        // Elapsed counts from startedAt, like each provider's duration: queued 5 min, building for 20s, usually 60s.
        let queued = deploy("q", .building, minutesAgo: 5, startedAgo: 20, duration: nil)
        check(BuildEstimate.phase(queued, typical: 60, at: now) == .left(40), "elapsed uses startedAt, not createdAt")
        check(BuildEstimate.phase(queued, typical: nil, at: now) == nil, "no estimate: no phase")
        // Still queued or setting up (no real build start yet): no estimate, rather than counting queue time down.
        let waiting = Deploy(id: "w", provider: .cloudflare, projectID: "p", projectName: "p", accountLabel: "fixture", team: "team",
                             state: .building, isProduction: true, branch: nil, message: nil, createdAt: now.addingTimeInterval(-300),
                             startedAt: nil, duration: nil, url: nil, siteURL: nil, projectURL: nil)
        check(BuildEstimate.phase(waiting, typical: 60, at: now) == nil, "no build start yet: no phase")
        check(BuildEstimate.phase(deploy("r"), typical: 60, at: now) == nil, "only building deploys get a phase")

        // Text in each state.
        func row(_ typical: TimeInterval, elapsed: TimeInterval) -> String {
            BuildEstimate.phase(deploy("b", .building, startedAgo: elapsed, duration: nil), typical: typical, at: now).map(BuildEstimate.rowText) ?? "nil"
        }
        func spoken(_ typical: TimeInterval, elapsed: TimeInterval) -> String {
            BuildEstimate.phase(deploy("b", .building, startedAgo: elapsed, duration: nil), typical: typical, at: now).map(BuildEstimate.spoken) ?? "nil"
        }
        check(row(60, elapsed: 20) == "~40s left", "under a minute: 10s steps (\(row(60, elapsed: 20)))")
        check(row(60, elapsed: 16) == "~40s left" && row(60, elapsed: 46) == "~10s left", "seconds round to the nearest 10")
        check(row(180, elapsed: 50) == "~2m left", "over a minute: whole minutes (\(row(180, elapsed: 50)))")
        check(row(120, elapsed: 60) == "~1m left", "one minute left (\(row(120, elapsed: 60)))")
        check(row(60, elapsed: 55) == "almost done", "under 10s left: almost done")
        check(row(120, elapsed: 170) == "almost done", "past the estimate but under 1.5x: almost done")
        check(row(120, elapsed: 181) == "usually 2m", "over 1.5x and 30s+ over: usually 2m (\(row(120, elapsed: 181)))")
        check(row(40, elapsed: 65) == "almost done", "over 1.5x but under 30s over: still almost done")
        check(row(40, elapsed: 71) == "usually 40s", "short builds say usually 40s once 30s over")
        check(spoken(60, elapsed: 20) == "about 40 seconds left", "VoiceOver: about 40 seconds left")
        check(spoken(120, elapsed: 60) == "about 1 minute left", "VoiceOver: about 1 minute left")
        check(spoken(120, elapsed: 200) == "taking longer than usual, usually 2 minutes", "VoiceOver: taking longer than usual")

        // Store: learns over polls (Cloudflare returns one build at a time), only for picked projects.
        let account = UUID()
        let store = FixtureStore()
        store.selected = ["p", "q"]
        func poll(_ latest: [Deploy], also other: [Deploy] = []) {
            store.projects = [Project(id: "p", name: "p", accountID: account, teamID: "t", team: "t", latest: latest),
                              Project(id: "unpicked", name: "unpicked", accountID: account, teamID: "t", team: "t", latest: other)]
            store.learnBuildTimes()
        }
        poll([deploy("b1", minutesAgo: 30, duration: 100)], also: [deploy("u1", project: "unpicked")])
        poll([deploy("b2", minutesAgo: 20, duration: 120)])
        check(store.typicalBuildTime("p") == nil, "two polls, two builds: no estimate yet")
        poll([deploy("b2", minutesAgo: 20, duration: 120)])
        check(store.buildSamples["p"]?.count == 2, "the same build seen twice counts once")
        poll([deploy("b3", minutesAgo: 10, duration: 140)])
        check(store.typicalBuildTime("p") == 120, "third poll's build: estimate is the median, 120s")
        check(store.buildSamples["unpicked"] == nil, "unpicked projects learn nothing")

        // Header text for one building deploy.
        let building = deploy("now", .building, minutesAgo: 1, startedAgo: 80, duration: nil)
        poll([building, deploy("b3", minutesAgo: 10, duration: 140)])
        check(store.headline(at: now) == "Not yet. 1 building, about 40s left.", "headline: \(store.headline(at: now))")
        check(store.headline(at: now.addingTimeInterval(35)) == "Not yet. 1 building, almost done.", "headline almost done")
        check(store.headline(at: now.addingTimeInterval(200)) == "Not yet. 1 building, usually takes 2m.", "headline overdue: usually takes 2m")
        store.projects.append(Project(id: "q", name: "q", accountID: account, teamID: "t", team: "t",
                                      latest: [deploy("other", .building, project: "q", minutesAgo: 1, duration: nil)]))
        check(store.headline(at: now) == "Not yet. 2 building.", "two building: headline unchanged")
        store.buildSamples = [:]
        poll([building])
        check(store.headline(at: now) == "Not yet. 1 building.", "no estimate: headline unchanged")

        // Forgetting.
        for build in ["b1", "b2", "b3"] { poll([deploy(build, minutesAgo: 5, duration: 60)]) }
        check(store.typicalBuildTime("p") == 60 && store.saved.contains("buildSamples"), "relearned and saved")
        store.selected.remove("p")
        check(store.buildSamples["p"] == nil, "untracking forgets the project's build times")
        store.selected.insert("p")
        for build in ["b1", "b2", "b3"] { poll([deploy(build, minutesAgo: 5, duration: 60)]) }
        store.accounts = [Account(id: account, label: "fixture", provider: .cloudflare)]
        store.stuckNotified = ["b3": now, "elsewhere": now] // b3 is the project's latest
        store.removeAccount(store.accounts[0])
        check(store.buildSamples["p"] == nil && store.selected.contains("p"), "removing the account forgets its projects' build times (picks stay)")
        check(store.stuckNotified == ["elsewhere": now], "and which of its builds were already called stuck, keeping other accounts'")
    }
}
'''.replace('METHODS', methods)

with tempfile.TemporaryDirectory(prefix='deployedyet-estimate-proof-') as tmp:
    path = Path(tmp)
    (path / 'Proof.swift').write_text(fixture)
    models = (root / 'Models.swift').read_text()
    models = models.replace(extract('func client(token:', models), '')
    (path / 'Models.swift').write_text(models)
    subprocess.run(['swiftc', str(path / 'Models.swift'), str(path / 'Proof.swift'), '-o', str(path / 'proof')], check=True)
    subprocess.run([str(path / 'proof')], check=True)
