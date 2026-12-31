# Vercel and Cloudflare failure details

## Vercel

A failed Vercel row (and its notification, search and VoiceOver text, which all read `Deploy.failureDetail`) says what broke, like `` src/pages/pricing.astro:12:40 - error astro: expected `,` but instead found `plans` ``.

- **Where it comes from.** `/v10/projects` deploys carry no error fields, so `VercelClient.failureDetails` reads two more endpoints per failed deploy, at most:
  1. `GET /v3/deployments/{id}/events?teamId=…&builds=1&direction=backward&limit=200`: the newest 200 build log lines, newest first (checked on a real failed deploy; `VercelClient.chronological` reverses them and skips an event that doesn't decode). `VercelClient.firstErrorLine` returns the first line, oldest first, that has `error` as a word of its own (not `/error`, `error.astro`, `@acme/error-tracking` or `errors`) or `module not found`, skipping summaries and noise (`- 25 errors`, `Found 3 errors`, `… exited with 1`, `exit code 1`, `npm ERR!`/`npm error`, `ELIFECYCLE`, `Build error occurred`, `Failed to compile`, Turbo's `exited (2)`, Turbopack's `build failed with N errors`, code frames like `>  8 | …` (also after a Turborepo `web:build: ` prefix), `Info:` lines, and lines with `warn`/`warning` unless they're a compiler error such as `Type error:` or `error TS2339`). After Vite's `error during build:` or a bare `Error:` (Next.js syntax errors) the next line counts.
  2. Only when the log has no such line: `GET /v13/deployments/{id}?teamId=…`, using `errorMessage` (`Command "npm run build" exited with 1`), else `errorCode`.
  Lines are tidied by `VercelClient.tidy`: ANSI escapes out, whitespace collapsed, `/vercel/path0/` and Cloudflare's `/opt/buildhome/repo/` dropped, cut to 160 characters with `…` (matching runs on the whole line, the cap only on what's shown).
- **Alias errors.** A deploy with an `aliasError` (the build worked, the domain didn't) is never read and keeps `message (code)`.
- **Which deploys.** `readyState == "ERROR"`, created in the last 7 days, newest 3 per team per refresh.
- **Cache.** `FailureReads` in `Models.swift`, shared with Cloudflare and keyed by deployment id, in memory for the session: a finished deploy never changes, so a good read (an empty one too) is never repeated, and the 5s polling pass reads nothing new. A failed read (403, 404, 429, network, any call) is retried no sooner than 10 minutes later and never replaces a good read made meanwhile by another account. `FailureReads.details` can't throw, so a failed read never marks the team unreachable or rate limited.
- **Notifications.** The reads happen inside `projects()`, before `Store.refresh()` calls `notifyFinished()`, so the failure notification already carries the line when the read works. The acknowledgement key (account, project, deploy id, `createdAt`, `failureSignature`) has no detail in it, so an acknowledged failure stays acknowledged when its detail arrives later.
- **Proof.** `app/Tests/vercel-failure-proof.py` (picker shapes, fallbacks, cache, retry, notification) and `app/Tests/vercel-failure-capture.py` (PNGs of the real menu).

## Cloudflare

A failed Workers Build or Pages deploy says what broke the same way, like `Could not find compiled Open Next config, did you run the build command?`. `CloudflareClient.explained` sets `Deploy.failureDetail` on the built rows, through the same `FailureReads` (limits, cache, 10-minute retry).

- **Where it comes from.**
  - Workers Builds: `GET /accounts/{id}/builds/builds/{uuid}/logs[?cursor=…]` returns `{"cursor","truncated","lines":[[ms,"text"],…]}` inside the usual envelope, oldest first, roughly 350 to 1,000 lines a page. It only pages forward and the error is at the end, so the app follows `cursor` while `truncated`, at most 10 pages. If the log still isn't at its end by then, nothing is picked from it: its start would name the wrong error.
  - Pages: `GET /accounts/{id}/pages/projects/{name}/deployments/{id}/history/logs` returns the whole log as `{"includes_container_logs","data":[{"ts","line"}]}`.
  - A log with no lines, or a Pages log with `includes_container_logs: false`, was read before Cloudflare stored it (the app can ask just after the build stops). That counts as a failed read, so it's read again after 10 minutes.
  - Both are covered by the token the app already asks for: Workers Builds Configuration: Read (the API docs call it Workers CI Read) and Cloudflare Pages: Read.
- **Which line.** `CloudflareClient.failureLine` looks only at the step that failed (after the last `Executing user … command:`, `Installing project dependencies:` or `Success: Build command completed`), because a big build prints plenty of `error` before a failed deploy. In order:
  1. `VercelClient.firstErrorLine`, with `✘ [ERROR]`, `ERROR` and the Pages `▲` prefix dropped. When it's wrangler's `A request to the Cloudflare API (…) failed.`, the next line (the reason) is shown instead.
  2. `Build failed: …` (Cloudflare refused the build), pnpm's `ERR_PNPM_…` or `sh: …: not found`.
  3. npm's first line of prose, skipping codes, paths and usage.
  4. Cloudflare's last `Failed: …` line, so `Failed: error occurred while running deploy command` reads `Deploy command failed`.
  5. What the row said before: `Build terminated`, the failed Pages stage, or nothing.
- **Variable values.** Wrangler prints every binding with its value before a deploy, and the layout depends on its version: `env.NAME ("value")` in a table that wraps when it's wide, or `- NAME: "value"` with objects as JSON over several lines. A value can hold a line break too, so no filter on single lines is enough. Two rules in `failureLine`, keep both:
  - After a line ending in `has access to the following bindings:`, or wrangler's warning that the local config `differs from the remote configuration of your Worker` (its diff prints changed values and wraps at the terminal width), only wrangler's `✘ [ERROR] …` lines count, plus the indented line right after `✘ [ERROR] A request to the Cloudflare API (…) failed.`. With neither, the row shows the `Failed: …` summary.
  - Anywhere, lines that start with `env.`, `- ` or `+ ` (wrangler's `- NAME: "value"` list, and its diff against the dashboard's config, which prints changed values before the bindings heading; also a shell's `set -x` echo) or `NAME=` (capitals) are skipped. This catches a build script that prints its variables one per line. It doesn't catch other shapes: an error line that a build tool or script writes with a secret in it is shown as is.
- **Which deploys.** Failed or terminated, created in the last 7 days, newest 3 per Cloudflare account per refresh, Workers and Pages together. None while the account itself is rate limited or unreachable, since the Store shows its last-known rows then.
- **Proof.** `app/Tests/cloudflare-failure-proof.py` (picker, paging, envelopes, cache, retry, refused logs through the real `projects()` with a stubbed network, notification) and `app/Tests/cloudflare-failure-capture.py` (PNGs of the real menu). To see a real log: `cf builds logs -q <build_uuid>` (without `-q` the output mangles escapes).
