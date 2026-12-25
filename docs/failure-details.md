# Vercel failure details

A failed Vercel row (and its notification, search and VoiceOver text, which all read `Deploy.failureDetail`) says what broke, like `` src/pages/pricing.astro:12:40 - error astro: expected `,` but instead found `plans` ``.

- **Where it comes from.** `/v10/projects` deploys carry no error fields, so `VercelClient.failureDetails` reads two more endpoints per failed deploy, at most:
  1. `GET /v3/deployments/{id}/events?teamId=…&builds=1&direction=backward&limit=200`: the newest 200 build log lines, newest first (reversed before picking). `VercelClient.firstErrorLine` returns the first line, oldest first, that matches `\berror\b` or `module not found`, skipping summaries and noise (`- 25 errors`, `Found 3 errors`, `… exited with 1`, `exit code 1`, `npm ERR!`/`npm error`, `ELIFECYCLE`, `Build error occurred`, `Failed to compile`, `warn…`). After Vite's `error during build:` the next line counts.
  2. Only when the log has no such line: `GET /v13/deployments/{id}?teamId=…`, using `errorMessage` (`Command "npm run build" exited with 1`), else `errorCode`.
  Lines are tidied by `VercelClient.tidy`: ANSI escapes out, whitespace collapsed, `/vercel/path0/` dropped, cut to 160 characters with `…` (matching runs on the whole line, the cap only on what's shown).
- **Alias errors.** A deploy with an `aliasError` (the build worked, the domain didn't) is never read and keeps `message (code)`.
- **Which deploys.** `readyState == "ERROR"`, created in the last 7 days, newest 3 per team per refresh.
- **Cache.** `VercelClient.failureReads`, keyed by deployment id, in memory for the session: a finished deploy never changes, so a good read (an empty one too) is never repeated, and the 5s polling pass reads nothing new. A failed read (403, 404, 429, network, either call) is retried no sooner than 10 minutes later and never replaces a good read made meanwhile by another account. `failureDetails` can't throw, so a failed read never marks the team unreachable or rate limited.
- **Notifications.** The reads happen inside `projects()`, before `Store.refresh()` calls `notifyFinished()`, so the failure notification already carries the line when the read works. The acknowledgement key (account, project, deploy id, `createdAt`, `failureSignature`) has no detail in it, so an acknowledged failure stays acknowledged when its detail arrives later.
- **Proof.** `app/Tests/vercel-failure-proof.py` (picker shapes, fallbacks, cache, retry, notification) and `app/Tests/vercel-failure-capture.py` (PNGs of the real menu).
