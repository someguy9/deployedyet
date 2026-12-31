#!/usr/bin/env python3
"""Failed Vercel deploys say what broke: compile the production code with synthetic build logs shaped like the real
events API (`GET /v3/deployments/{id}/events?builds=1&direction=backward`, newest first, ANSI colors in `text`) and
the deployment (`GET /v13/deployments/{id}`: `errorCode`, `errorMessage`), and check every rule.

Models.swift + VercelClient.swift in one file (their wire types are private), plus Store's `post` with notifications
captured, never delivered. Covers: the first error line for Astro, Next.js, tsc, Vite and npm logs, ANSI and path
tidying, the 160-character cap, the fallback to errorMessage and then to the alias error, which deploys get a read
(newest 3 per team, last 7 days, never an alias failure), the session cache, the 10-minute retry after a failed read,
a good read never replaced, the deploy's failureDetail, search and the notification body.

No network: reads go through fake readers. `failureDetails` can't throw (a throwing version fails to compile here), so
a failed read can't fail the team's fetch and mark it unreachable. DEPLOYEDYET_SOURCES points at another Sources
folder (e.g. a deliberately broken copy) to show the checks fail there.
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
vercel = (root / 'VercelClient.swift').read_text()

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
        setvbuf(stdout, nil, _IONBF, 0)
        let now = Date()
        func check(_ ok: @autoclosure () -> Bool, _ message: String) { if !ok() { print("FAIL \(message)"); exit(1) }; print("PASS \(message)") }
        let pick = VercelClient.firstErrorLine
        let esc = "\u{1B}"

        // MARK: the first error line, oldest first, for the shapes common builds print
        let astro = ["Running \"npm run build\"", "> site@0.0.1 build", "> astro check && astro build",
                     "\(esc)[96msrc/pages/pricing.astro\(esc)[0m:\(esc)[93m12\(esc)[0m:\(esc)[93m40\(esc)[0m - \(esc)[91merror\(esc)[0m\(esc)[90m astro: \(esc)[0mexpected `,` but instead found `plans`",
                     "", "12     title: 'Our plans'", "                                         ~~~~~",
                     "\(esc)[96msrc/pages/pricing.astro\(esc)[0m:\(esc)[93m12\(esc)[0m:\(esc)[93m48\(esc)[0m - \(esc)[91merror\(esc)[0m ts(1005): ',' expected.",
                     "", "Result (18 files): ", "- 2 errors", "- 0 warnings", "- 1 hint", "",
                     "Error: [BUILD_UTILS_SPAWN_1] Command \"npm run build\" exited with 1"]
        check(pick(astro) == "src/pages/pricing.astro:12:40 - error astro: expected `,` but instead found `plans`",
              "Astro: the first error line, ANSI colors stripped: \(pick(astro) ?? "nil")")
        let nextType = ["Creating an optimized production build ...", "Failed to compile.", "", "./app/page.tsx:5:7",
                        "Type error: Type 'string' is not assignable to type 'number'.", "", "  3 | export default function Page() {",
                        "Next.js build worker exited with code: 1 and signal: null", "Error: Command \"npm run build\" exited with 1"]
        check(pick(nextType) == "Type error: Type 'string' is not assignable to type 'number'.", "Next.js type error: \(pick(nextType) ?? "nil")")
        let nextModule = ["Failed to compile.", "", "./app/layout.tsx", "Module not found: Can't resolve '@/lib/analytics'",
                          "https://nextjs.org/docs/messages/module-not-found", "", "> Build failed because of webpack errors",
                          " ELIFECYCLE  Command failed with exit code 1.", "Error: Command \"pnpm run build\" exited with 1"]
        check(pick(nextModule) == "Module not found: Can't resolve '@/lib/analytics'", "Next.js module not found: \(pick(nextModule) ?? "nil")")
        let webpack = ["> Build error occurred", "Module not found: Error: Can't resolve './theme' in '/vercel/path0/src/components'"]
        check(pick(webpack) == "Module not found: Error: Can't resolve './theme' in 'src/components'", "webpack, Vercel's checkout path dropped: \(pick(webpack) ?? "nil")")
        let tsc = ["> tsc -p .", "src/server/routes.ts(3,5): error TS2322: Type 'string' is not assignable to type 'number'.",
                   "src/server/routes.ts(9,1): error TS2304: Cannot find name 'handler'.", "", "Found 2 errors in the same file, starting at: src/server/routes.ts:3",
                   "Error: Command \"npm run build\" exited with 2"]
        check(pick(tsc) == "src/server/routes.ts(3,5): error TS2322: Type 'string' is not assignable to type 'number'.", "tsc: \(pick(tsc) ?? "nil")")
        let vite = ["vite v6.0.1 building for production...", "transforming...", "✓ 12 modules transformed.", "\(esc)[31merror during build:\(esc)[39m",
                    "[vite]: Rollup failed to resolve import \"chart.js\" from \"/vercel/path0/src/main.ts\".",
                    "This is most likely unintended because it can break your application at runtime.", "Error: Command \"vite build\" exited with 1"]
        check(pick(vite) == "[vite]: Rollup failed to resolve import \"chart.js\" from \"src/main.ts\".", "Vite: the line after `error during build:`: \(pick(vite) ?? "nil")")
        let npm = ["npm ERR! code ELIFECYCLE", "npm ERR! errno 1", "npm error Lifecycle script `build` failed with error:", "npm error code 1",
                   " ELIFECYCLE  Command failed with exit code 1.", "error Command failed with exit code 1.", "- 1 error", "- 3 errors", "Found 1 error.", "Found 3 errors.",
                   "Build error occurred", "Failed to compile.", "Error:", "Error: Command \"npm run build\" exited with 1",
                   "Error: [BUILD_UTILS_SPAWN_1] Command \"npm run build\" exited with 1"]
        check(pick(npm) == nil, "only summaries and npm lifecycle noise: no line (\(pick(npm) ?? "nil"))")
        check(pick(["warning: no-error-on-unmatched-pattern is deprecated", "WARN deprecated eslint@8: error formatter changed"]) == nil, "warnings that mention error are skipped")
        check(pick([]) == nil && pick(["Build Completed in /vercel/output [12s]"]) == nil, "no error line in the log: nil")
        // "error" inside a route, file or package name isn't an error line (and an Info: line isn't either).
        let astroRoute = ["\u{2502} src/pages/error.astro", "  \u{2514}\u{2500} /error/index.html (+2ms)", "Completed in 1.2s.",
                          "Error: No Output Directory named \"dist\" found after the Build completed."]
        check(pick(astroRoute) == "Error: No Output Directory named \"dist\" found after the Build completed.", "an /error route isn't the error: \(pick(astroRoute) ?? "nil")")
        let nextRoute = ["Route (app)", "\u{251C} \u{25CB} /error", "\u{251C} \u{25CB} /error-boundary", "\u{2514} \u{25CB} /errors",
                         "Error: The file \"/vercel/path0/.next/routes-manifest.json\" couldn't be found."]
        check(pick(nextRoute) == "Error: The file \".next/routes-manifest.json\" couldn't be found.", "Next.js /error routes skipped: \(pick(nextRoute) ?? "nil")")
        let turbo = ["\u{2022} Packages in scope: @acme/web, @acme/error-tracking", "\u{2022} Running build in 2 packages",
                     "@acme/web:build: src/index.ts(4,1): error TS2304: Cannot find name 'track'."]
        check(pick(turbo) == "@acme/web:build: src/index.ts(4,1): error TS2304: Cannot find name 'track'.", "a package named error-tracking skipped: \(pick(turbo) ?? "nil")")
        let sentry = ["[@sentry/nextjs - Node.js] Info: Sending error and performance data to Sentry", "Failed to compile.",
                      "Type error: Property 'id' does not exist on type 'User'."]
        check(pick(sentry) == "Type error: Property 'id' does not exist on type 'User'.", "an Info: line about errors skipped: \(pick(sentry) ?? "nil")")
        check(pick(["ERROR  Nuxt Build Error: [vite]: Rollup failed"]) != nil && pick(["FATAL ERROR: Reached heap limit Allocation failed"]) != nil
              && pick(["error TS2322: Type 'x'"]) != nil && pick(["src/errorBoundary.tsx compiled", "errorCount=0", "x.error.log"]) == nil,
              "ERROR, FATAL ERROR: and error TS match; errorBoundary, errorCount and .error.log don't")

        // A warning that mentions error, wherever "warn" sits in the line, isn't the error.
        let warned = ["[@sentry/nextjs] It seems like you don't have a global error handler set up. It is recommended that you add a 'global-error.js' file (you can suppress this warning by setting SENTRY_SUPPRESS_GLOBAL_ERROR_HANDLER_FILE_WARNING=1)",
                      "./app/page.tsx", "12:6  Warning: React Hook useEffect has a missing dependency: 'error'.", "12:00:01 [WARN] [vite] error overlay disabled",
                      "web:build: ERROR: command finished with error: command (/vercel/path0/apps/web) exited (2)",
                      "Type error: Argument of type 'number' is not assignable to parameter of type 'string'."]
        check(pick(warned) == "Type error: Argument of type 'number' is not assignable to parameter of type 'string'.", "Sentry, ESLint and Astro warnings and Turbo's summary skipped: \(pick(warned) ?? "nil")")
        check(pick(["src/components/error-boundary.tsx compiled", "console.error is deprecated here", "Compiled error-free in 2s"]) == nil, "error-boundary, console.error and error-free aren't errors")

        let variant = ["Failed to compile.", "./components/status.tsx:8:20",
                       "Type error: Type '\"warning\"' is not assignable to type '\"default\" | \"destructive\"'.", "",
                       "   6 | export function Status({ error }: Props) {", ">  8 |     <Alert variant={error ? \"destructive\" : \"warning\"}>"]
        check(pick(variant) == "Type error: Type '\"warning\"' is not assignable to type '\"default\" | \"destructive\"'.", "a type error about a \"warning\" variant still wins, code frames never: \(pick(variant) ?? "nil")")
        check(pick(["   6 | export function Status({ error }: Props) {", "src/log.ts(3,5): error TS2339: Property 'warn' does not exist on type 'Logger'."])
              == "src/log.ts(3,5): error TS2339: Property 'warn' does not exist on type 'Logger'.", "tsc error about warn kept, code frame skipped")
        let prefixed = variant.map { $0.isEmpty ? $0 : "web:build: \($0)" }
        check(pick(prefixed) == "web:build: Type error: Type '\"warning\"' is not assignable to type '\"default\" | \"destructive\"'.", "the same with Turborepo's task prefix: \(pick(prefixed) ?? "nil")")
        check(pick([">  4 |   if (error) throw error", "web:build:  12 |   return { data, error }"]) == nil, "code frames quoting error, marked or prefixed, are skipped")
        check(pick(["Module not found: Can't resolve './warning'"]) == "Module not found: Can't resolve './warning'"
              && pick(["Error: Failed to collect page data for /warnings"]) == "Error: Failed to collect page data for /warnings",
              "a path or route named warning doesn't make an error a warning")
        check(pick(["Type error: Type '{ cols: number; }' is not assignable to type '{ cols: 1 | 2 | 3; }'."]) != nil
              && pick(["web:build: src/a.ts(3,5): error TS2322: Type '{ v: 1 | 2; }' is not assignable to type 'Props'."]) != nil,
              "a number union inside a type isn't a code frame")
        let turbopack = ["Error: Turbopack build failed with 1 errors:", "./app/page.tsx:1:1", "Module not found: Can't resolve 'chart.js'"]
        check(pick(turbopack) == "Module not found: Can't resolve 'chart.js'", "Turbopack's summary skipped: \(pick(turbopack) ?? "nil")")

        let swc = ["Failed to compile.", "", "./app/docs/page.tsx", "Error: ", "  \(esc)[31mx\(esc)[0m Unexpected token `main`. Expected jsx identifier", "Caused by:", "    Syntax Error",
                   "Error: Command \"npm run build\" exited with 1"]
        check(pick(swc) == "Unexpected token `main`. Expected jsx identifier", "Next.js syntax error: the line after a bare `Error:`: \(pick(swc) ?? "nil")")

        // MARK: the events response as Vercel sends it with direction=backward: newest first, ANSI in text, an odd event
        let wire = Data("""
        [{"created":3,"type":"stderr","serial":"3","text":"Error: [BUILD_UTILS_SPAWN_1] Command \\"npm run build\\" exited with 1"},
         {"created":2,"type":"stdout","serial":"2","text":"src/b.ts(2,1): error TS2304: Cannot find name 'b'."},
         {"created":2,"type":"delimiter","serial":"2b","text":{"odd":true}},
         {"created":1,"type":"stdout","serial":"1","text":"\\u001b[96msrc/a.ts\\u001b[0m(1,1): error TS2304: Cannot find name 'a'."},
         {"created":0,"type":"command","serial":"0"}]
        """.utf8)
        let lines = VercelClient.chronological(try JSONDecoder().decode([Lossy<VEvent>].self, from: wire))
        check(lines.count == 3 && lines.last?.hasPrefix("Error: [BUILD_UTILS") == true, "events decode newest-first to oldest-first lines; an odd event is skipped (\(lines.count))")
        check(pick(lines) == "src/a.ts(1,1): error TS2304: Cannot find name 'a'.", "the first error in time wins, not the last: \(pick(lines) ?? "nil")")

        let long = "src/lib/" + String(repeating: "very-long-module-name/", count: 10) + "index.ts:1:1 - error TS1005: ';' expected."
        let capped = pick(["   \(long)   "]) ?? ""
        check(capped.count == 160 && capped.hasSuffix("…") && capped.hasPrefix("src/lib/very-long"), "capped at 160 characters with an ellipsis (\(capped.count))")
        check(pick(["  error   TS1005:\t';'  expected.  "]) == "error TS1005: ';' expected.", "whitespace trimmed and collapsed")

        // MARK: which deploys get a read, and the cache
        let iso = { (daysAgo: Double) in (now.timeIntervalSince1970 - daysAgo * 86_400) * 1000 }
        func dep(_ id: String, _ state: String = "ERROR", daysAgo: Double = 0.01, alias: String? = nil) -> VDeployment {
            let a = alias.map { ",\"aliasError\":{\"message\":\"\($0)\",\"code\":\"DOMAIN_VERIFICATION_FAILED\"}" } ?? ""
            return try! JSONDecoder().decode(VDeployment.self, from: Data("{\"id\":\"\(id)\",\"createdAt\":\(iso(daysAgo)),\"readyState\":\"\(state)\"\(a)}".utf8))
        }
        var logs: [String] = []
        var errors: [String] = []
        var logAnswers: [String: [String]] = [:]
        var errorAnswers: [String: String] = [:]
        var refuse: Set<String> = []
        var interleave: String? = nil // another account reads it well while this read is still out, then this one fails
        func details(_ deploys: [VDeployment], at time: Date = now) async -> [String: String] {
            await VercelClient.failureDetails(deploys, now: time) { id in
                logs.append(id)
                if id == interleave {
                    interleave = nil
                    _ = await details([dep(id)], at: time)
                    throw ReadError()
                }
                if refuse.contains(id) { throw ReadError() }
                return logAnswers[id] ?? []
            } error: { id in
                errors.append(id)
                if refuse.contains(id) { throw ReadError() }
                return errorAnswers[id]
            }
        }

        let quiet = [dep("dpl_ready", "READY"), dep("dpl_building", "BUILDING"), dep("dpl_queued", "QUEUED"), dep("dpl_canceled", "CANCELED"),
                     dep("dpl_old", daysAgo: 8), dep("dpl_alias", alias: "The domain example.dev could not be verified")]
        let none = await details(quiet)
        check(logs.isEmpty && errors.isEmpty && none.isEmpty, "ready, building, queued, canceled, 8-day-old and alias failures: no read (\(logs))")

        logAnswers["dpl_a"] = astro
        logAnswers["dpl_b"] = npm
        errorAnswers["dpl_b"] = "Command \"npm run build\" exited with 1"
        let first = await details([dep("dpl_a"), dep("dpl_b", daysAgo: 0.02)])
        check(first["dpl_a"] == "src/pages/pricing.astro:12:40 - error astro: expected `,` but instead found `plans`", "the log's error line is the detail")
        check(first["dpl_b"] == "Command \"npm run build\" exited with 1", "no error line: falls back to the deployment's errorMessage")
        check(logs == ["dpl_a", "dpl_b"] && errors == ["dpl_b"], "the deployment is read only when the log has no error line (\(errors))")
        logs = []; errors = []
        let again = await details([dep("dpl_a"), dep("dpl_b", daysAgo: 0.02)], at: now.addingTimeInterval(86_400 * 3))
        check(logs.isEmpty && errors.isEmpty && again == first, "a good read is kept for the session: the 5s pass and days later read nothing")

        // Nothing in either: no detail, and not asked again (a finished deploy doesn't change).
        let empty = await details([dep("dpl_c")])
        check(empty["dpl_c"] == nil && logs == ["dpl_c"] && errors == ["dpl_c"], "nothing in the log or the deployment: no detail")
        _ = await details([dep("dpl_c")])
        check(logs.count == 1, "an empty read is still a read: not repeated")
        logs = []; errors = []

        let newest = (0..<5).map { dep("dpl_n\($0)", daysAgo: Double($0) * 0.1) }.shuffled()
        _ = await details(newest)
        check(logs == ["dpl_n0", "dpl_n1", "dpl_n2"], "newest 3 failed deploys per team only (\(logs))")
        logs = []; errors = []

        // A failed read: no detail, retried no sooner than 10 minutes later, and never thrown to the team's fetch.
        refuse = ["dpl_r"]
        let refused = await details([dep("dpl_r")])
        check(logs == ["dpl_r"] && refused.isEmpty, "a failed read gives no detail and doesn't throw")
        _ = await details([dep("dpl_r")], at: now.addingTimeInterval(9 * 60))
        check(logs.count == 1, "not retried within 10 minutes")
        refuse = []
        logAnswers["dpl_r"] = tsc
        let retried = await details([dep("dpl_r")], at: now.addingTimeInterval(11 * 60))
        check(logs.count == 2 && retried["dpl_r"]?.hasPrefix("src/server/routes.ts(3,5): error TS2322") == true, "retried after 10 minutes, and then kept")
        // The log read worked but the deployment read failed: that's a failed read too.
        logAnswers["dpl_s"] = ["Build Completed"]
        refuse = ["dpl_s"]
        let half = await details([dep("dpl_s")])
        check(half.isEmpty, "a failed deployment read after an empty log: no detail")
        // A failure after a good read (another account, a later blip) never replaces it.
        refuse = ["dpl_r"]
        let kept = await details([dep("dpl_r")], at: now.addingTimeInterval(3600))
        check(kept == retried && logs.count == 3, "a good read stays good")
        refuse = []
        logAnswers["dpl_t"] = vite
        interleave = "dpl_t"
        logs = []
        _ = await details([dep("dpl_t")])
        let raced = await details([dep("dpl_t")], at: now.addingTimeInterval(60))
        check(logs == ["dpl_t", "dpl_t"] && raced["dpl_t"]?.hasPrefix("[vite]: Rollup") == true,
              "a read that fails after another account's good read doesn't replace it (\(logs))")

        // MARK: the deploy
        let team = try JSONDecoder().decode(Team.self, from: Data(#"{"id":"team_x","slug":"acme","name":"Acme"}"#.utf8))
        let account = Account(label: "fixture", provider: .vercel)
        func project(_ deployment: String, _ failures: [String: String] = [:]) -> Deploy {
            let p = try! JSONDecoder().decode(VProject.self, from: Data("{\"id\":\"prj\",\"name\":\"storefront\",\"latestDeployments\":[\(deployment)]}".utf8))
            return p.project(team: team, account: account, failures: failures).latest[0]
        }
        let build = #"{"id":"dpl_a","createdAt":1700000000000,"readyState":"ERROR","target":"production","meta":{"githubCommitMessage":"Add pricing page","githubCommitRef":"main"}}"#
        let explained = project(build, ["dpl_a": first["dpl_a"]!])
        check(explained.state == .failed && explained.failureDetail == first["dpl_a"], "the deploy carries the log line")
        let unread = project(build)
        check(unread.state == .failed && unread.failureDetail == nil, "an unread failure: still failed, no detail")
        check(explained.failureSignature == unread.failureSignature && explained.id == unread.id && explained.createdAt == unread.createdAt,
              "the acknowledgement key (id, createdAt, signature) doesn't change when the detail arrives")
        let alias = #"{"id":"dpl_al","createdAt":1700000000000,"readyState":"ERROR","aliasError":{"message":"The domain example.dev could not be verified","code":"DOMAIN_VERIFICATION_FAILED"}}"#
        check(project(alias).failureDetail == "The domain example.dev could not be verified (DOMAIN_VERIFICATION_FAILED)", "an alias failure keeps its own text")
        let ready = #"{"id":"dpl_ok","createdAt":1700000000000,"readyState":"READY"}"#
        check(project(ready, ["dpl_ok": "stale"]).failureDetail == nil, "a ready deploy never shows a failure detail")
        check(DeployFilter(query: "pricing.astro").matches(explained), "search finds the log line")

        // MARK: notification body
        FixtureStore().post(explained)
        check(delivered.last?.content.body == "\(first["dpl_a"]!)\nAdd pricing page" && delivered.last?.content.subtitle == "Build failed. Click to see why.",
              "the notification leads with the log line, then the commit subject")
    }
}
'''.replace('POST', post).replace('NOTIFICATION', notification)

with tempfile.TemporaryDirectory(prefix='deployedyet-vercel-failure-proof-') as tmp:
    path = Path(tmp)
    (path / 'proof.swift').write_text(models + '\n' + vercel + '\n' + fixture)
    subprocess.run(['swiftc', '-parse-as-library', str(path / 'proof.swift'), '-o', str(path / 'proof')], check=True)
    subprocess.run([str(path / 'proof')], check=True)
