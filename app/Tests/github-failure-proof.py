#!/usr/bin/env python3
"""Failed GitHub Actions deploys name the failing job and step: compile the production code with synthetic data shaped
like the real jobs API (`GET /repos/{repo}/actions/runs/{id}/attempts/{n}/jobs`) and check every rule.

Models.swift + GitHubClient.swift in one file (their wire types are private), plus Store's `post` with notifications
captured, never delivered. Covers: the jobs summary, which runs get a read (and which never do), the attempt in the
path, the session cache and the 10-minute retry after a failed read, the deploy's failureDetail and workflow lines,
search, and the notification body.

No network: reads go through a fake reader. DEPLOYEDYET_SOURCES points at another Sources folder (e.g. a deliberately
broken copy) to show the checks fail there.
"""
from pathlib import Path
import os
import subprocess
import tempfile

root = Path(os.environ.get('DEPLOYEDYET_SOURCES') or Path(__file__).resolve().parents[2] / 'app/Sources')
store_source = (root / 'Store.swift').read_text()

def extract(start, text=store_source):
    pos = text.index(start)
    brace = text.index('{', pos)
    depth, end = 1, brace + 1
    while depth:
        depth += (text[end] == '{') - (text[end] == '}')
        end += 1
    return text[pos:end]

post = extract('private func post(').replace('private ', '').replace('UNUserNotificationCenter.current().add(', 'fixtureAdd(')
notification = extract('enum DeployNotification')
models = (root / 'Models.swift').read_text()
models = models.replace(extract('func client(token:', models), '')
github = (root / 'GitHubClient.swift').read_text()

fixture = r'''
import SwiftUI
import UserNotifications

var delivered: [UNNotificationRequest] = []
func fixtureAdd(_ request: UNNotificationRequest) { delivered.append(request) }
final class FixtureStore { POST }
NOTIFICATION

struct ReadError: Error {}

@main struct Proof {
    static func main() async throws {
        let now = Date()
        let iso = ISO8601DateFormatter()
        func check(_ ok: @autoclosure () -> Bool, _ message: String) { if !ok() { print("FAIL \(message)"); exit(1) }; print("PASS \(message)") }
        let account = Account(label: "fixture", provider: .github)
        let repo = Repo(stub: "acme/site")

        // MARK: the summary, from jobs shaped like the real response
        func jobs(_ json: String) -> JobsResponse {
            try! JSONDecoder().decode(JobsResponse.self, from: Data("{\"total_count\":9,\"jobs\":\(json)}".utf8))
        }
        func job(_ name: String, _ conclusion: String?, steps: [(String, String?)] = []) -> String {
            let s = steps.enumerated().map { "{\"name\":\"\($0.element.0)\",\"status\":\"completed\",\"conclusion\":\($0.element.1.map { "\"\($0)\"" } ?? "null"),\"number\":\($0.offset + 1)}" }
            return "{\"id\":\(name.hashValue & 0xffff),\"name\":\"\(name)\",\"status\":\"completed\",\"conclusion\":\(conclusion.map { "\"\($0)\"" } ?? "null"),\"html_url\":\"https://github.com/acme/site/actions/runs/1/job/2\",\"steps\":[\(s.joined(separator: ","))]}"
        }
        let one = jobs("[\(job("test", "failure", steps: [("Set up job", "success"), ("Run npm test", "failure"), ("Post checkout", "skipped")]))]")
        check(one.summary == "test › Run npm test", "one failed job, one failed step: \(one.summary ?? "nil")")
        let noStep = jobs("[\(job("deploy", "failure", steps: [("Set up job", "success")]))]")
        check(noStep.summary == "deploy failed", "a failed job with no failed step: \(noStep.summary ?? "nil")")
        let timedOut = jobs("[\(job("e2e", "timed_out", steps: [("Run playwright", "cancelled")]))]")
        check(timedOut.summary == "e2e timed out", "a timed-out job: \(timedOut.summary ?? "nil")")
        // vercel/next.js run 49881292399: two builds failed on one step, a summary job failed on `exit 1`, the rest skipped.
        let nextjs = jobs("[\(job("build-next / build", "failure", steps: [("Run ANALYZE=1 pnpm build", "failure")])),\(job("test devlow package / build", "failure", steps: [("Run ANALYZE=1 pnpm build", "failure")])),\(job("lint", "skipped")),\(job("test unit", "skipped")),\(job("thank you, next", "failure", steps: [("Run exit 1", "failure")]))]")
        check(nextjs.summary == "build-next / build › Run ANALYZE=1 pnpm build (+2 more)", "the real next.js shape, first in API order + 2 more: \(nextjs.summary ?? "nil")")
        let failFast = jobs("[\(job("test (18)", "cancelled", steps: [("Run npm test", "cancelled")])),\(job("test (20)", "failure", steps: [("Run npm test", "failure")])),\(job("deploy", "skipped")),\(job("test (22)", "cancelled"))]")
        check(failFast.summary == "test (20) › Run npm test", "cancelled and skipped jobs (fail-fast, needs) are ignored: \(failFast.summary ?? "nil")")
        check(jobs("[]").summary == nil && jobs("[\(job("a", "success")),\(job("b", "cancelled")),\(job("c", "skipped"))]").summary == nil,
              "no failed jobs: no summary")
        check(jobs("[\(job("still going", nil))]").summary == nil, "a job with no conclusion isn't a failure")

        // MARK: which runs get a jobs read, and the path each one reads
        func run(_ id: Int, _ status: String, _ conclusion: String? = nil, sha: String = "abc", name: String? = nil, event: String = "push",
                 attempt: Int = 1, hoursAgo: Double = 1, startedHoursAgo: Double? = nil) -> Run {
            let created = iso.string(from: now.addingTimeInterval(-hoursAgo * 3600))
            let started = iso.string(from: now.addingTimeInterval(-(startedHoursAgo ?? hoursAgo) * 3600))
            let json = """
            {"id":\(id),"name":"\(name ?? "Workflow \(id)")","head_branch":"main","head_sha":"\(sha)","event":"\(event)","status":"\(status)",
             "conclusion":\(conclusion.map { "\"\($0)\"" } ?? "null"),"run_attempt":\(attempt),"created_at":"\(created)","run_started_at":"\(started)",
             "updated_at":"\(created)","html_url":"https://github.com/acme/site/actions/runs/\(id)","head_commit":{"message":"Ship it\\n\\nbody"}}
            """
            return try! JSONDecoder().decode(Run.self, from: Data(json.utf8))
        }
        var asked: [String] = []
        var answers: [String: JobsResponse] = [:]
        var refuse: Set<String> = []
        func summaries(_ runs: [Run], at time: Date = now) async -> [Int: String] {
            await GitHubClient.failureSummaries(repo: "acme/site", runs: runs, now: time) { path in
                asked.append(path)
                if refuse.contains(path) { throw ReadError() }
                return answers[path] ?? jobs("[]")
            }
        }
        let path = { (id: Int, attempt: Int) in "/repos/acme/site/actions/runs/\(id)/attempts/\(attempt)/jobs" }

        let quiet = [run(10, "completed", "success"), run(11, "in_progress"), run(12, "queued"), run(13, "completed", "cancelled"),
                     run(14, "completed", "startup_failure"), run(15, "waiting"), run(16, "completed", "skipped"),
                     run(17, "completed", "failure", event: "schedule"), run(18, "completed", "failure", hoursAgo: 8 * 24)]
        let none = await summaries(quiet)
        check(asked.isEmpty && none.isEmpty, "ready, building, queued, canceled, startup_failure, waiting, skipped, scheduled and 8-day-old runs: no read (\(asked))")
        check(repo.project(runs: [run(14, "completed", "startup_failure")], account: account).latest[0].workflows?.first?.detail == "Could not start"
              && repo.project(runs: [run(14, "completed", "startup_failure")], account: account).latest[0].failureDetail == nil,
              "startup_failure keeps Could not start and no failureDetail")

        answers[path(20, 1)] = one
        answers[path(21, 2)] = timedOut
        let first = await summaries([run(20, "completed", "failure"), run(21, "completed", "timed_out", attempt: 2), run(22, "completed", "success")])
        check(asked == [path(20, 1), path(21, 2)] && first == [20: "test › Run npm test", 21: "e2e timed out"],
              "failure and timed_out runs are read; a re-run reads its own attempt (\(asked))")
        asked = []
        let again = await summaries([run(20, "completed", "failure"), run(21, "completed", "timed_out", attempt: 2)], at: now.addingTimeInterval(86_400 * 3))
        check(asked.isEmpty && again == first, "a good read is kept for the session, no TTL: no second call days later")
        // Attempt 3 of run 21 failed differently: a new attempt is a new read, of its own data.
        answers[path(21, 3)] = noStep
        let third = await summaries([run(21, "completed", "failure", attempt: 3)])
        check(asked == [path(21, 3)] && third == [21: "deploy failed"], "attempt 3 reads attempt 3, not the cached attempt 2")
        asked = []

        let newest = (30..<36).map { run($0, "completed", "failure", hoursAgo: Double(36 - $0)) }.reversed() // newest first, like the API
        _ = await summaries(Array(newest))
        check(asked == [path(35, 1), path(34, 1), path(33, 1)], "newest 3 failed runs per repo only (\(asked))")
        asked = []
        // A re-run that just failed keeps its old created_at, so the API lists it last; it still counts as newest.
        let rerun = [run(50, "completed", "failure", hoursAgo: 1), run(51, "completed", "failure", hoursAgo: 2),
                     run(52, "completed", "failure", hoursAgo: 3), run(53, "completed", "failure", attempt: 2, hoursAgo: 10, startedHoursAgo: 0.1)]
        _ = await summaries(rerun)
        check(asked == [path(53, 2), path(50, 1), path(51, 1)], "a just-failed re-run is among the newest 3 (\(asked))")
        asked = []

        // A failed read: no detail, retried no sooner than 10 minutes later.
        refuse = [path(40, 1)]
        let refused = await summaries([run(40, "completed", "failure")])
        check(asked == [path(40, 1)] && refused.isEmpty, "a failed read gives no summary")
        _ = await summaries([run(40, "completed", "failure")], at: now.addingTimeInterval(9 * 60))
        check(asked.count == 1, "not retried within 10 minutes")
        refuse = []
        answers[path(40, 1)] = one
        let retried = await summaries([run(40, "completed", "failure")], at: now.addingTimeInterval(11 * 60))
        check(asked.count == 2 && retried == [40: "test › Run npm test"], "retried after 10 minutes, and then kept")
        // A failure after a good read (another account, a later blip) never replaces it.
        refuse = [path(40, 1)]
        let kept = await summaries([run(40, "completed", "failure")], at: now.addingTimeInterval(3600))
        check(kept == [40: "test › Run npm test"] && asked.count == 2, "a good read stays good")
        refuse = []
        asked = []

        // MARK: the deploy and its workflow lines
        func deploy(_ runs: [Run], _ failures: [Int: String] = [:]) -> Deploy {
            repo.project(runs: runs, failures: failures, account: account).latest[0]
        }
        let single = deploy([run(50, "completed", "failure", name: "Deploy")], [50: "deploy › Run wrangler deploy"])
        check(single.state == .failed && single.failureDetail == "deploy › Run wrangler deploy", "single run: the summary, no prefix")
        check(single.workflows?.first?.detail == "deploy › Run wrangler deploy", "its workflow line shows the summary instead of Failed")
        check(single.failureSignature == "50:1", "the failure signature doesn't change with the detail (no repeat notification)")
        let unread = deploy([run(51, "completed", "failure", name: "Deploy")])
        check(unread.state == .failed && unread.failureDetail == nil && unread.workflows?.first?.detail == "Failed",
              "failed read: still failed, plain Failed, no detail")
        let timedRun = deploy([run(52, "completed", "timed_out", name: "Deploy")])
        check(timedRun.workflows?.first?.detail == "Timed out", "a timed-out run without a summary still says Timed out")

        let ci = run(60, "completed", "failure", name: "CI", hoursAgo: 1)
        let lint = run(61, "completed", "failure", name: "Lint", hoursAgo: 2)
        let pages = run(62, "completed", "success", name: "Pages", hoursAgo: 1)
        let multi = deploy([lint, ci, pages], [60: "build › Run npm test", 61: "eslint › Run npm run lint"])
        check(multi.failureDetail == "CI: build › Run npm test (+1 more workflow)", "several workflows: newest named, others counted: \(multi.failureDetail ?? "nil")")
        check(multi.workflows?.map(\.detail) == ["build › Run npm test", "eslint › Run npm run lint", "Ready"], "each failed workflow line carries its own summary")
        let multiOne = deploy([lint, ci, pages], [61: "eslint › Run npm run lint"])
        check(multiOne.failureDetail == "Lint: eslint › Run npm run lint", "only one explained: prefixed, no count: \(multiOne.failureDetail ?? "nil")")
        let three = deploy([lint, ci, run(63, "completed", "failure", name: "E2E", hoursAgo: 0.5)], [60: "a › b", 61: "c › d", 63: "e2e timed out"])
        check(three.failureDetail == "E2E: e2e timed out (+2 more workflows)", "plural count: \(three.failureDetail ?? "nil")")
        let building = deploy([ci, run(64, "in_progress", name: "Deploy")], [60: "build › Run npm test"])
        check(building.state == .building && building.failureDetail == nil, "a deploy still building carries no failure detail")
        check(building.workflows?.first { $0.id == 60 }?.detail == "build › Run npm test", "but its failed workflow line already says why")

        check(DeployFilter(query: "npm test").matches(single) == false && DeployFilter(query: "wrangler").matches(single)
              && DeployFilter(query: "deploy").matches(single), "search finds the failure detail")
        let cached = try JSONDecoder().decode(Deploy.self, from: JSONEncoder().encode(multi))
        check(cached == multi, "the detail round-trips through the disk cache")

        // MARK: notification body
        let store = FixtureStore()
        store.post(single)
        check(delivered.last?.content.body == "deploy › Run wrangler deploy\nDeploy: Ship it" && delivered.last?.content.subtitle == "Build failed. Click to see why.",
              "failed with detail: detail, then the commit subject; subtitle kept")
        store.post(unread)
        check(delivered.last?.content.body == "Deploy: Ship it", "failed without detail: the commit subject as before")
        var vercel = Deploy(id: "v", provider: .vercel, projectID: "p", projectName: "web", accountLabel: "a", team: "t", state: .failed,
                            isProduction: true, branch: "main", message: nil, createdAt: now, startedAt: nil, duration: nil,
                            url: nil, siteURL: nil, projectURL: nil)
        vercel.failureDetail = "Command \"npm run build\" exited with 1"
        store.post(vercel)
        check(delivered.last?.content.body == "Command \"npm run build\" exited with 1\nmain · production", "any provider, no subject: the detail, then where it went")
        var ready = Deploy(id: "r", provider: .vercel, projectID: "p", projectName: "web", accountLabel: "a", team: "t", state: .ready,
                       isProduction: true, branch: "main", message: "Ship it", createdAt: now, startedAt: nil, duration: nil,
                       url: nil, siteURL: nil, projectURL: nil)
        ready.failureDetail = "stale"
        store.post(ready)
        check(delivered.last?.content.body == "Ship it", "a ready deploy never shows a failure detail")
    }
}
'''.replace('POST', post).replace('NOTIFICATION', notification)

with tempfile.TemporaryDirectory(prefix='deployedyet-github-failure-proof-') as tmp:
    path = Path(tmp)
    (path / 'proof.swift').write_text(models + '\n' + github + '\n' + fixture)
    subprocess.run(['swiftc', '-parse-as-library', str(path / 'proof.swift'), '-o', str(path / 'proof')], check=True)
    subprocess.run([str(path / 'proof')], check=True)
