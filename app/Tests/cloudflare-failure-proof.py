#!/usr/bin/env python3
"""Failed Cloudflare builds say what broke: compile the production code with synthetic build logs shaped like the real
ones (Workers Builds `GET /builds/builds/{uuid}/logs`: `[[ms, "line"]]` pages, oldest first, `cursor` while `truncated`;
Pages `GET /pages/projects/{name}/deployments/{id}/history/logs`: `{"data":[{"ts","line"}]}`) and check every rule.

Models.swift + VercelClient.swift + CloudflareClient.swift in one file (their wire types are private), plus Store's
`post` with notifications captured, never delivered. Covers: the picked line for each kind of failure, noise, variable
values in every layout wrangler prints, the summary fallback, tidying, which deploys get a read (newest 3 per account,
last 7 days), the session cache, the 10-minute retry, a good read never replaced, and the whole `projects()` call with a
URLProtocol stub answering URLSession.shared: envelopes, paging and its cap, a refused, empty or broken log read that
costs only the detail, then the row, search and the notification body.

No network. DEPLOYEDYET_SOURCES points at another Sources folder (e.g. a deliberately broken copy) to show the checks
fail there.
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
# Both clients have a private `User`; one file needs two names.
cloudflare = (root / 'CloudflareClient.swift').read_text().replace('Envelope<User>', 'Envelope<CFUser>').replace('struct User: Decodable', 'struct CFUser: Decodable')

fixture = r'''
import SwiftUI
import UserNotifications

var delivered: [UNNotificationRequest] = []
func fixtureAdd(_ request: UNNotificationRequest) { delivered.append(request) }
final class FixtureStore { POST }
NOTIFICATION

struct ReadError: Error {}

/// Answers by path, plus `?cursor=` when there is one. Anything else is a 404.
final class FakeAPI: URLProtocol {
    struct Answer { var status = 200; var body = "{}" }
    nonisolated(unsafe) static var answers: [String: Answer] = [:]
    nonisolated(unsafe) static var asked: [String] = []
    static let lock = NSLock()
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        let url = request.url!
        let cursor = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems?.first { $0.name == "cursor" }?.value
        let key = url.path.replacingOccurrences(of: "/client/v4", with: "") + (cursor.map { "?\($0)" } ?? "")
        let answer = Self.lock.withLock { Self.asked.append(key); return Self.answers[key] ?? Answer(status: 404) }
        client?.urlProtocol(self, didReceive: HTTPURLResponse(url: url, statusCode: answer.status, httpVersion: "HTTP/1.1", headerFields: [:])!, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(answer.body.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
    static func logCalls() -> [String] { lock.withLock { defer { asked = [] }; return asked.filter { $0.contains("/logs") } } }
}

@main struct Proof {
    static func main() async throws {
        setvbuf(stdout, nil, _IONBF, 0)
        let now = Date()
        func check(_ ok: @autoclosure () -> Bool, _ message: String) { if !ok() { print("FAIL \(message)"); exit(1) }; print("PASS \(message)") }
        func expect(_ log: [String], _ want: String?, _ message: String) {
            let got = CloudflareClient.failureLine(log)
            check(got == want && got?.contains("hunter2") != true, "\(message): \(got ?? "nil")")
        }
        let esc = "\u{1B}"
        let start = ["Initializing build environment...", "Success: Finished initializing build environment", "Cloning repository...",
                     "Installing project dependencies: npm clean-install --progress=false", "", "added 250 packages, and audited 251 packages in 18s"]
        let built = start + ["Executing user build command: npm run build", "Creating an optimized production build ...", "Success: Build command completed"]
        let telemetry = ["Cloudflare collects anonymous telemetry about your usage of Wrangler. Learn more at https://github.com/cloudflare/workers-sdk/tree/main/packages/wrangler/telemetry.md", ""]
        let wranglerEnd = ["", "If you think this is a bug then please create an issue at https://github.com/cloudflare/workers-sdk/issues/new/choose",
                           "🪵  Logs were written to \"/opt/buildhome/.config/.wrangler/logs/wrangler-2026-01-01_00-00-00_000.log\"", "Wrangler deploy failed with exit code 1."]
        let deployFailed = "Failed: error occurred while running deploy command"
        let buildFailed = "Failed: error occurred while running build command"

        // MARK: the line for each kind of failure
        let api = "✘ [ERROR] A request to the Cloudflare API (/accounts/0123456789abcdef0123456789abcdef/workers/scripts/storefront/deployments) failed."
        let bindings = ["env.ERROR_WEBHOOK (\"error value-that-stays-private\")      Environment Variable         ", "env.ASSETS      Assets "]
        let apiLog = built + ["Executing user deploy command: npx wrangler deploy", ""] + bindings + telemetry
            + [api, "", "  The uploaded script has no registered event handlers. [code: 10068]", "  "] + wranglerEnd + [deployFailed]
        expect(apiLog, "The uploaded script has no registered event handlers. [code: 10068]", "wrangler API failure: the reason on the next line, not the endpoint")
        expect(built + ["Executing user deploy command: npx wrangler deploy"] + telemetry + [api] + wranglerEnd + [deployFailed],
               String(api.dropFirst("✘ [ERROR] ".count)), "wrangler API failure with no reason: the request that failed")
        expect(built + ["Executing user deploy command: npx wrangler deploy", "✘ [ERROR] Could not resolve \"./theme\"", "", "    src/index.ts:1:22:", deployFailed],
               "Could not resolve \"./theme\"", "wrangler's marker is dropped")
        let openNext = built + ["Executing user deploy command: npx wrangler deploy", "", " ⛅️ wrangler 4.160.0", "────────────────────",
                                "ERROR Could not find compiled Open Next config, did you run the build command?", ""] + telemetry + ["✘ [ERROR] ", "", ""] + wranglerEnd + [deployFailed]
        expect(openNext, "Could not find compiled Open Next config, did you run the build command?", "OpenNext ERROR line")
        expect(built + ["Executing user deploy command: npx wrangler deploy", ""] + telemetry + ["✘ [ERROR] ", ""] + wranglerEnd + [deployFailed],
               "Deploy command failed", "wrangler's empty ✘ [ERROR] is skipped, then the summary")
        expect(start + ["Executing user build command: npm run ci", "✔ an unknown error key falls back to the default (0.16ms)", "ℹ fail 0",
                        "App directory: /opt/buildhome/repo", "Next.js version : 15.5.25", "ERROR Next.js version 15.5.25 is not supported by the Next.js team.",
                        "Major versions are supported for 2 years from their release date.", buildFailed],
               "Next.js version 15.5.25 is not supported by the Next.js team.", "a passing test named after an error is skipped")
        expect(start + ["Executing user build command: npx opennextjs-cloudflare build", "npm error could not determine executable to run",
                        "npm error A complete log of this run can be found in: /opt/buildhome/.npm/_logs/2026-01-01T00_00_00_000Z-debug-0.log", buildFailed],
               "npm error could not determine executable to run", "npm's own error")
        let usage = Array(start.prefix(4)) + ["npm error code EUSAGE", "npm error", "npm error `npm ci` can only install packages when your package.json and package-lock.json are in sync.",
                     "npm error", "npm error Missing: left-pad@9.0.0 from lock file", "npm error", "npm error Clean install a project", "npm error", "npm error Usage:", "npm error npm ci",
                     "npm error", "npm error Options:", "npm error [--install-strategy <hoisted|nested|shallow|linked>] [--legacy-bundling]", "npm error aliases: clean-install, ic",
                     "npm error Run \"npm help ci\" for more info", "npm error A complete log of this run can be found in: /opt/buildhome/.npm/_logs/x.log", "Failed: error occurred while installing tools or dependencies"]
        expect(usage, "npm error `npm ci` can only install packages when your package.json and package-lock.json are in sync.", "npm ci usage dump: the first line of prose")
        expect(start + ["Executing user build command: npm run build", "npm error Lifecycle script `build` failed with error:", "npm error code 1", "npm error path /opt/buildhome/repo/web",
                        "npm error workspace web@0.1.0", "npm error location /opt/buildhome/repo/web", "npm error command failed", "npm error command sh -c vite build", buildFailed],
               "Build command failed", "npm lifecycle noise only: the summary")
        expect(start + ["Executing user build command: `npm run build`", "[plugin a:b] [SOURCEMAP_BROKEN] Sourcemap is likely to be incorrect",
                        "[INEFFECTIVE_DYNAMIC_IMPORT] node_modules/x/default-global-error.js is dynamically imported", "/bin/sh: 1: >: not found", buildFailed],
               "/bin/sh: 1: >: not found", "a command the shell can't find")
        expect(start + ["Executing user build command: npm run build", "sh: 1: astro: not found", "npm error code 127", buildFailed], "sh: 1: astro: not found", "the same from npm's shell")
        expect(["Initializing build environment...", "Success: Finished initializing build environment",
                "Build failed: Your build is configured with a build token that belongs to a user who has left your organization.\nTo fix: Go to your Worker > Settings > Builds > API token."],
               "Build failed: Your build is configured with a build token that belongs to a user who has left your organization.", "Cloudflare refused the build: only the first line of a two-line entry")
        expect(["An internal error occurred. Please retry your build. If this problem persists, contact Cloudflare support."],
               "An internal error occurred. Please retry your build. If this problem persists, contact Cloudflare support.", "a one-line log")
        let pagesLog = ["Cloning repository...", "Success: Finished cloning repository files", "Installing project dependencies: npm clean-install --progress=false",
                        "Executing user command: npx @cloudflare/next-on-pages@1", "▲  > next build", "▲  ▲ Next.js 14.1.0", "▲  ", "▲  Failed to compile.", "▲  ", "▲  ./src/app/docs/page.tsx", "▲  Error: ",
                        "▲   \(esc)[31mx\(esc)[0m Unexpected token `main`. Expected jsx identifier", "▲     ,-[\(esc)[36;1;4m/opt/buildhome/repo/src/app/docs/page.tsx\(esc)[0m:79:1]",
                        "▲  \(esc)[2m79\(esc)[0m |     <main>", "▲  Caused by:", "▲     Syntax Error", "▲  > Build failed because of webpack errors", "▲  Error: Command \"npm run build\" exited with 1", "",
                        "⚡️ The Vercel build (`npx vercel build`) command failed. For more details see the Vercel logs above.",
                        "Failed: Error while executing user command. Exited with error code: 1", "Failed: build command exited with code: 1", buildFailed]
        expect(pagesLog, "Unexpected token `main`. Expected jsx identifier", "Pages ▲ lines: the syntax error after a bare Error:")
        expect(["Executing user command: npm run build", "▲  Type error: Type 'string' is not assignable to type 'number'.", "▲  Error: Command \"npm run build\" exited with 1", buildFailed],
               "Type error: Type 'string' is not assignable to type 'number'.", "Pages ▲ prefix is dropped")

        // MARK: only the failed step, the summaries, tidying
        expect(start + ["Executing user build command: npm run build", "Error: could not reach the font CDN, using the fallback", "Success: Build command completed",
                        "Executing user deploy command: npx wrangler deploy", deployFailed], "Deploy command failed", "an error the build survived isn't why the deploy failed")
        expect(start + ["Executing user build command: make", "make: *** [all] Stop.", "Failed: build command exited with code: 1", buildFailed], "Build command failed", "no error line: the last summary")
        expect(Array(start.prefix(4)) + ["Failed: error occurred while installing tools or dependencies"], "Installing tools or dependencies failed", "the install summary")
        expect(["Failed: unable to clone the repository"], "Unable to clone the repository", "another summary keeps its words")
        expect(["Initializing build environment..."], nil, "nothing useful in the log")
        expect([], nil, "an empty log")
        // Wrangler's bindings in every layout it has had. The values hold "error", the real error comes after them.
        let listed = built + ["Executing user deploy command: npx wrangler deploy", "", "Total Upload: 10.00 KiB / gzip: 3.00 KiB", "Your Worker has access to the following bindings:"]
        let theme = ["", "✘ [ERROR] Could not resolve \"./theme\"", "", "    src/index.ts:1:22:"] + wranglerEnd + [deployFailed]
        let layouts: [(name: String, lines: [String])] = [
            ("- NAME: \"value\"", ["- Vars:", "  - LOG_LEVEL: \"error\""]),
            ("- NAME: \"value\" with a secret", ["- Vars:", "  - NOTE: \"error token=hunter2\""]),
            ("an object over several lines", ["- Vars:", "  - CONFIG: {", " \"level\": \"error\",", " \"token\": \"hunter2\"", "}"]),
            ("a table that wraps the value", ["Binding                Resource", "env.NOTE", "  \"error hunter2\"       Environment Variable"]),
            ("a line break in the value", ["Binding                Resource", "env.NOTE (\"first line\nerror hunter2\")      Environment Variable"]),
        ]
        for (name, lines) in layouts {
            expect(listed + lines + theme, "Could not resolve \"./theme\"", "bindings, \(name): the real error")
            expect(listed + lines + ["", api, "", "  The uploaded script has no registered event handlers. [code: 10068]", ""] + wranglerEnd + [deployFailed],
                   "The uploaded script has no registered event handlers. [code: 10068]", "bindings, \(name): the API's reason")
            expect(listed + lines + [api, "error hunter2", deployFailed], String(api.dropFirst("✘ [ERROR] ".count)), "bindings, \(name): only an indented line is the reason")
            expect(listed + lines + [deployFailed], "Deploy command failed", "bindings, \(name): no error, the summary")
        }
        expect(listed + ["env.NOTE (\"a", "sh: hunter2: not found", "npm error hunter2", "Build failed: hunter2", "ERR_PNPM_X hunter2\")", deployFailed], "Deploy command failed", "bindings: no other pattern reads a value either")
        expect(built + ["Executing user deploy command: npx wrangler deploy", "- Vars:", "  - NOTE: \"error token=hunter2\"", deployFailed], "Deploy command failed", "- NAME: is dropped without the heading too")
        // Wrangler's diff against the dashboard's config comes before the bindings heading and prints changed values.
        let diff = ["Executing user deploy command: npx wrangler deploy", "  {", "    vars: {", "-    LOG_LEVEL: \"info\"", "+    LOG_LEVEL: \"error\"", "+    NOTE: \"error token=hunter2\"", "+    \"error hunter2\"", "    }", "  }"]
        expect(built + diff + theme, "Could not resolve \"./theme\"", "config diff: the real error")
        expect(built + diff + [deployFailed], "Deploy command failed", "config diff: no error, the summary")
        // esbuild wraps the diff at the terminal width, so a long value's second line starts with neither + nor -.
        let warned = ["Executing user deploy command: npx wrangler deploy", "▲ [WARNING] The local configuration being used (generated from your local configuration file) differs from the remote configuration of your Worker set via the Cloudflare Dashboard:",
                      "  {", "    vars: {", "  +    NOTE: \"this is a long variable value that goes on well past the", "  eighty column limit and then an error token=hunter2 follows it and it goes", "  on\"", "    }", "  }"]
        expect(built + warned + theme, "Could not resolve \"./theme\"", "wrapped config diff: the real error")
        expect(built + warned + ["", api, "", "  Bad thing. [code: 1]", ""] + wranglerEnd + [deployFailed], "Bad thing. [code: 1]", "wrapped config diff: the API's reason")
        expect(built + warned + [deployFailed], "Deploy command failed", "wrapped config diff: no error, the summary")
        expect(start + ["Executing user build command: ./build.sh", "+ NOTE='error hunter2'", buildFailed], "Build command failed", "a shell's set -x echo is skipped")
        expect(start + ["Executing user build command: ./build.sh", "LOG_LEVEL=error", "  API_TOKEN=\"error hunter2\"", "Error: Could not resolve \"./theme\"", buildFailed],
               "Error: Could not resolve \"./theme\"", "a script that prints its variables: the real error")
        expect(Array(start.prefix(3)) + ["Installing project dependencies: pnpm install --frozen-lockfile", " ERR_PNPM_OUTDATED_LOCKFILE  Cannot install with \"frozen-lockfile\" because pnpm-lock.yaml is not up to date with package.json",
                                         "", "Failed: error occurred while installing tools or dependencies"],
               "ERR_PNPM_OUTDATED_LOCKFILE Cannot install with \"frozen-lockfile\" because pnpm-lock.yaml is not up to date with package.json", "pnpm's own error")
        check(CloudflareClient.failureLine(bindings + [deployFailed]) == "Deploy command failed", "a variable's value is never the line")
        expect(["Executing user build command: tsc", "\(esc)[96m/opt/buildhome/repo/src/a.ts\(esc)[0m(1,1):   error TS2304: Cannot find name 'a'.", buildFailed],
               "src/a.ts(1,1): error TS2304: Cannot find name 'a'.", "colors, spaces and Cloudflare's checkout path dropped")
        let long = CloudflareClient.failureLine(["✘ [ERROR] " + String(repeating: "long reason ", count: 30)]) ?? ""
        check(long.count <= 160 && long.hasSuffix("…") && long.hasPrefix("long reason"), "a long line is cut with an ellipsis (\(long.count))")

        // MARK: which deploys get a read, and the cache
        func deploy(_ id: String, _ state: DeployState = .failed, daysAgo: Double = 0.01, pages: Bool = false, detail: String? = nil) -> Deploy {
            let created = now.addingTimeInterval(-daysAgo * 86_400)
            return Deploy(id: id, provider: .cloudflare, projectID: pages ? "cf-pages:\(id)" : "cf-worker:acc:\(id)", projectName: id, accountLabel: "fixture", team: "Acme",
                          state: state, isProduction: true, branch: "main", message: "Add pricing page", createdAt: created, startedAt: created, duration: nil, url: nil, siteURL: nil,
                          projectURL: nil, failureDetail: detail)
        }
        var read: [String] = []
        var answers: [String: [String]] = [:]
        var refuse: Set<String> = []
        var interleave: String?
        func details(_ deploys: [Deploy], at time: Date = now) async -> [String: String] {
            let projects = deploys.map { Project(id: $0.projectID, name: $0.projectName, accountID: UUID(), teamID: "acc", team: "Acme", latest: [$0]) }
            let out = await CloudflareClient.explained(projects, now: time) { d in
                read.append(d.id)
                if d.id == interleave { // another account reads it well while this read is out, then this one fails
                    interleave = nil
                    _ = await details([d], at: time)
                    throw ReadError()
                }
                if refuse.contains(d.id) { throw ReadError() }
                return answers[d.id, default: ["Initializing build environment..."]]
            }
            check(out.count == deploys.count && zip(out, deploys).allSatisfy { $0.latest.count == 1 && $0.latest[0].id == $1.id && $0.latest[0].state == $1.state }, "every row is kept (\(deploys.count))")
            return Dictionary(uniqueKeysWithValues: out.flatMap(\.latest).compactMap { d in d.failureDetail.map { (d.id, $0) } })
        }
        let quiet = await details([deploy("live", .ready), deploy("building", .building), deploy("canceled", .canceled), deploy("old", daysAgo: 7.1, detail: "Build terminated")])
        check(read.isEmpty && quiet == ["old": "Build terminated"], "live, building, canceled and week-old deploys: no read (\(read))")
        _ = await details((0..<5).map { deploy("n\($0)", daysAgo: Double($0) * 0.1, pages: $0 == 1) }.shuffled())
        check(read == ["n0", "n1", "n2"], "newest 3 failed deploys per account, Workers and Pages together (\(read))")
        read = []
        answers["a"] = openNext
        let good = await details([deploy("a")])
        let again = await details([deploy("a")], at: now.addingTimeInterval(86_400 * 3))
        check(read == ["a"] && again == good && good["a"]?.hasPrefix("Could not find compiled") == true, "a good read is kept for the session")
        read = []
        answers["b"] = []
        let empty = await details([deploy("b", detail: "Build terminated")])
        _ = await details([deploy("b", detail: "Build terminated")], at: now.addingTimeInterval(9 * 60))
        check(read == ["b"] && empty["b"] == "Build terminated", "an empty log keeps the text the deploy had, not read again within 10 minutes")
        answers["b"] = openNext
        let filled = await details([deploy("b", detail: "Build terminated")], at: now.addingTimeInterval(11 * 60))
        check(read == ["b", "b"] && filled["b"]?.hasPrefix("Could not find compiled") == true, "an empty log is read again after 10 minutes")
        read = []
        let quietLog = await details([deploy("q", detail: "Build terminated")])
        _ = await details([deploy("q")], at: now.addingTimeInterval(3600))
        check(read == ["q"] && quietLog["q"] == "Build terminated", "a log with nothing useful is read once")
        read = []
        refuse = ["r"]
        let refused = await details([deploy("r", pages: true, detail: "Build failed")])
        check(read == ["r"] && refused == ["r": "Build failed"], "a failed read keeps the text the deploy had")
        _ = await details([deploy("r")], at: now.addingTimeInterval(9 * 60))
        check(read == ["r"], "not retried within 10 minutes")
        refuse = []
        answers["r"] = usage
        let retried = await details([deploy("r")], at: now.addingTimeInterval(11 * 60))
        check(read == ["r", "r"] && retried["r"]?.hasPrefix("npm error `npm ci`") == true, "retried after 10 minutes")
        refuse = ["r"]
        let kept = await details([deploy("r")], at: now.addingTimeInterval(3600))
        check(kept == retried && read.count == 2, "a good read stays good")
        read = []
        answers["t"] = apiLog
        interleave = "t"
        _ = await details([deploy("t")])
        let raced = await details([deploy("t")], at: now.addingTimeInterval(60))
        check(read == ["t", "t"] && raced["t"]?.hasPrefix("The uploaded script") == true, "a read that fails after another account's good read doesn't replace it (\(read))")

        // MARK: the whole call, as Cloudflare answers it
        URLProtocol.registerClass(FakeAPI.self)
        func json(_ value: Any) -> String { String(data: try! JSONSerialization.data(withJSONObject: value, options: .fragmentsAllowed), encoding: .utf8)! }
        func envelope(_ result: Any) -> FakeAPI.Answer { .init(body: json(["success": true, "errors": [], "messages": [], "result": result, "result_info": ["total_pages": 1]] as [String: Any])) }
        func page(_ lines: [String], next: String? = nil) -> FakeAPI.Answer {
            let rows: [Any] = lines.enumerated().map { [1_797_359_195_690 + $0.offset, $0.element] as [Any] } + [["odd": true]]
            return envelope(["cursor": next as Any? ?? NSNull(), "truncated": next != nil, "lines": rows] as [String: Any])
        }
        let iso = { (minutesAgo: Double) in now.addingTimeInterval(-minutesAgo * 60).formatted(.iso8601) }
        func build(_ uuid: String, _ outcome: String = "fail", minutesAgo: Double) -> [String: Any] {
            ["build_uuid": uuid, "status": "stopped", "build_outcome": outcome, "created_on": iso(minutesAgo), "running_on": iso(minutesAgo), "stopped_on": iso(minutesAgo - 1),
             "build_trigger_metadata": ["branch": "main", "commit_message": "Add pricing page", "commit_hash": "a1b2c3d4", "deploy_command": "npx wrangler deploy"]]
        }
        func scripts(_ names: [String]) -> FakeAPI.Answer { envelope(names.map { ["id": $0, "tag": "tag-\($0)", "etag": "e", "modified_on": iso(9_000)] }) }
        func pages(_ name: String, _ id: String, minutesAgo: Double) -> FakeAPI.Answer {
            envelope([["id": "p-\(name)", "name": name, "latest_deployment": ["id": id, "environment": "production", "created_on": iso(minutesAgo), "latest_stage": ["name": "build", "status": "failure"]]] as [String: Any]])
        }
        let account = Account(label: "fixture", provider: .cloudflare)
        let client = CloudflareClient(token: "synthetic")
        func fetch() async throws -> (rows: [String: Deploy], unreachable: Int, limited: Bool) {
            let r = try await client.projects(account: account, teams: [], discover: true)
            return (Dictionary(uniqueKeysWithValues: r.projects.map { ($0.name, $0.latest[0]) }), r.unreachable.count, r.rateLimited)
        }
        let base = "/accounts/acc"
        let shared: [String: FakeAPI.Answer] = ["/accounts": envelope([["id": "acc", "name": "Acme"]])]
        FakeAPI.answers = shared.merging([
            "\(base)/workers/scripts": scripts(["api", "shop"]),
            "\(base)/builds/builds/latest": envelope(["builds": ["tag-api": build("u-api", minutesAgo: 5), "tag-shop": build("u-shop", "terminated", minutesAgo: 6)]]),
            // The error is on the last of three pages; the first has an error line the build survived.
            "\(base)/builds/builds/u-api/logs": page(start + ["Executing user build command: npm run build", "Error: retrying the font download"], next: "WzEsMV0"),
            "\(base)/builds/builds/u-api/logs?WzEsMV0": page(["Success: Build command completed", "Executing user deploy command: npx wrangler deploy"], next: "WzIsMl0"),
            "\(base)/builds/builds/u-api/logs?WzIsMl0": page([api, "", "  The uploaded script has no registered event handlers. [code: 10068]", deployFailed]),
            "\(base)/builds/builds/u-shop/logs": page(["An internal error occurred. Please retry your build. If this problem persists, contact Cloudflare support."]),
            "\(base)/pages/projects": pages("docs", "d-docs", minutesAgo: 7),
            "\(base)/pages/projects/docs/deployments/d-docs/history/logs": envelope(["total": pagesLog.count, "includes_container_logs": true, "data": pagesLog.map { ["ts": "2026-01-01T00:00:00Z", "line": $0] }] as [String: Any]),
        ]) { $1 }
        let live = try await fetch()
        let firstCalls = FakeAPI.logCalls()
        check(live.rows["api"]?.failureDetail == "The uploaded script has no registered event handlers. [code: 10068]", "Workers Build: read to the last page (\(live.rows["api"]?.failureDetail ?? "nil"))")
        check(live.rows["shop"]?.failureDetail?.hasPrefix("An internal error occurred.") == true, "a terminated build says why instead of Build terminated")
        check(live.rows["docs"]?.failureDetail == "Unexpected token `main`. Expected jsx identifier", "Pages: the whole log in one call (\(live.rows["docs"]?.failureDetail ?? "nil"))")
        check(live.unreachable == 0 && !live.limited && live.rows.count == 3 && firstCalls.count == 5, "3 pages, 1 page and 1 Pages log: 5 calls (\(firstCalls.count))")
        let second = try await fetch()
        let secondCalls = FakeAPI.logCalls()
        check(secondCalls.isEmpty && second.rows["api"]?.failureDetail == live.rows["api"]?.failureDetail, "the next check reads no logs")

        // A log that never ends: 10 pages, then today's text. An error at its start isn't why it failed.
        FakeAPI.answers = shared.merging(["\(base)/workers/scripts": scripts(["huge"]), "\(base)/pages/projects": envelope([Any]()),
                                          "\(base)/builds/builds/latest": envelope(["builds": ["tag-huge": build("u-huge", "terminated", minutesAgo: 5)]]),
                                          "\(base)/builds/builds/u-huge/logs": page(["Executing user build command: make", "Error: out of disk space"], next: "c1")]) { $1 }
        for n in 1..<40 { FakeAPI.answers["\(base)/builds/builds/u-huge/logs?c\(n)"] = page(["line \(n)"], next: "c\(n + 1)") }
        let huge = try await fetch()
        let hugeCalls = FakeAPI.logCalls()
        check(hugeCalls.count == 10 && huge.rows["huge"]?.failureDetail == "Build terminated", "an endless log stops at 10 pages and keeps the text it had (\(hugeCalls.count))")
        FakeAPI.answers["\(base)/builds/builds/latest"] = envelope(["builds": ["tag-huge": build("u-loop", minutesAgo: 5)]])
        FakeAPI.answers["\(base)/builds/builds/u-loop/logs"] = page(["a"], next: "same")
        FakeAPI.answers["\(base)/builds/builds/u-loop/logs?same"] = page(["b"], next: "same")
        _ = try await fetch()
        let loopCalls = FakeAPI.logCalls()
        check(loopCalls.count == 2, "a repeating cursor stops (\(loopCalls.count))")

        // Read too soon: Cloudflare's Pages log has no build output in it yet. The deploy keeps its text and counts as a failed read.
        FakeAPI.answers = shared.merging(["\(base)/workers/scripts": scripts([]), "\(base)/pages/projects": pages("early", "d-early", minutesAgo: 1),
                                          "\(base)/pages/projects/early/deployments/d-early/history/logs": envelope(["total": 1, "includes_container_logs": false, "data": [["ts": "2026-01-01T00:00:00Z", "line": "Error: not the build's"]]] as [String: Any])]) { $1 }
        let early = try await fetch()
        _ = FakeAPI.logCalls()
        check(early.rows["early"]?.failureDetail == "Build failed", "a Pages log without the build's output keeps the text it had (\(early.rows["early"]?.failureDetail ?? "nil"))")
        let retriedEarly = await FailureReads.details([(id: "d-early", createdAt: now)], now: Date().addingTimeInterval(601)) { _ in "read again" }
        check(retriedEarly == ["d-early": "read again"], "and is read again after 10 minutes")

        // Refused, rate limited, broken and half-read logs: the rows keep what they said and the account stays healthy.
        for (n, status) in [403, 404, 429, 500, 200].enumerated() {
            let (u, d) = ("u-bad\(n)", "d-bad\(n)")
            FakeAPI.answers = shared.merging(["\(base)/workers/scripts": scripts(["w", "x"]), "\(base)/pages/projects": pages("site", d, minutesAgo: 3),
                                              "\(base)/builds/builds/latest": envelope(["builds": ["tag-w": build(u, minutesAgo: 1), "tag-x": build(u + "t", "terminated", minutesAgo: 2)]]),
                                              "\(base)/builds/builds/\(u)/logs": page(["Error: only half of the log"], next: "next"),
                                              "\(base)/builds/builds/\(u)/logs?next": .init(status: status, body: "not json"),
                                              "\(base)/builds/builds/\(u)t/logs": .init(status: status, body: #"{"result":null}"#),
                                              "\(base)/pages/projects/site/deployments/\(d)/history/logs": .init(status: status, body: #"{"result":null}"#)]) { $1 }
            let bad = try await fetch()
            _ = try await fetch()
            let calls = FakeAPI.logCalls()
            check(bad.rows["w"]?.state == .failed && bad.rows["w"]?.failureDetail == nil && bad.rows["x"]?.failureDetail == "Build terminated" && bad.rows["site"]?.failureDetail == "Build failed"
                  && bad.unreachable == 0 && !bad.limited && bad.rows.count == 3 && calls.count == 4,
                  "\(status == 200 ? "undecodable logs" : "HTTP \(status) on the logs"): today's text, nothing unreachable, not asked again (\(calls.count))")
        }

        // The account itself is rate limited: no log reads on top.
        FakeAPI.answers = shared.merging(["\(base)/workers/scripts": .init(status: 429), "\(base)/pages/projects": pages("limited", "d-limited", minutesAgo: 3)]) { $1 }
        let limited = try await fetch()
        let limitedCalls = FakeAPI.logCalls()
        check(limited.limited && limited.unreachable == 1 && limitedCalls.isEmpty, "a rate-limited account isn't asked for logs")

        // MARK: what reads it
        let explained = live.rows["api"]!
        var unread = explained
        unread.failureDetail = nil
        check(explained.failureSignature == unread.failureSignature && explained.failureSignature == nil, "the acknowledgement key has no detail in it")
        check(DeployFilter(query: "registered event").matches(explained), "search finds the log line")
        FixtureStore().post(explained)
        check(delivered.last?.content.body == "The uploaded script has no registered event handlers. [code: 10068]\nAdd pricing page" && delivered.last?.content.subtitle == "Build failed. Click to see why.",
              "the notification leads with the log line, then the commit subject")
    }
}
'''.replace('POST', post).replace('NOTIFICATION', notification)

with tempfile.TemporaryDirectory(prefix='deployedyet-cloudflare-failure-proof-') as tmp:
    path = Path(tmp)
    (path / 'proof.swift').write_text('\n'.join([models, vercel, cloudflare, fixture]))
    subprocess.run(['swiftc', '-parse-as-library', str(path / 'proof.swift'), '-o', str(path / 'proof')], check=True)
    subprocess.run([str(path / 'proof')], check=True)
