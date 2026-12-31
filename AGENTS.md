# Deployed Yet?

A Mac menu bar app (`app/`, Tuist + SwiftUI) and its website (`site/`, Astro on a Cloudflare Worker, deployedyet.com).

## Keep the website in step with the app

The site shows the app as HTML rebuilt from the Swift views, not screenshots, so it goes stale unless it's updated alongside the app.

When a change alters what the app shows or how it works, update the site in the same change:

- `site/src/components/MenuMock.astro` mirrors `app/Sources/MenuView.swift` (header, filters, sections, rows, footer).
- `site/src/components/SettingsMock.astro` mirrors `app/Sources/SettingsView.swift` (sidebar, account pane, project groups).
- `site/src/lib/site.ts` and `site/src/pages/index.astro` hold the provider token permissions, what each provider tracks, features, the tour list and the FAQ. A new token permission also goes in the app's hint (`Provider` in `app/Sources/Models.swift`) and the README table.
- `providerPages` in `site/src/lib/site.ts` holds the copy for the provider landing pages (`/vercel`, `/cloudflare`, `/github-actions`, built by `site/src/pages/[provider].astro`). They're there for search, so keep their titles leading with the search phrase. A new page also goes in `site/public/sitemap.xml`.
- `site/src/pages/privacy.astro` covers anything that changes what leaves the Mac.

Match the app's real strings, sizes in points and order. When you can't tell if the site needs a change, check: does the mock or copy still describe the app as it now is?

## Proving UI changes

No screen access in this session? Render the real view in-process and count re-renders: [docs/native-proof.md](docs/native-proof.md). Run the `app/Tests/*.py` checks before a PR.

How the "~40s left" build estimate learns and forgets, and when a build counts as stuck (one notification each): [docs/build-estimates.md](docs/build-estimates.md).

Token expiry (where each provider reports it, the 12-hour read limit, the 7-day warning): [docs/token-expiry.md](docs/token-expiry.md).

A failed GitHub Actions deploy reads its attempt's jobs (`/actions/runs/{id}/attempts/{n}/jobs`) to name the failing job and step: newest 3 failed runs per repo from the last 7 days, cached per attempt for the session, a failed read retried after 10 minutes and never marking the repo unreachable. Checked by `app/Tests/github-failure-proof.py`; `app/Tests/github-failure-capture.py` renders it.

Fly.io (`FlyClient`, one GraphQL read of every org, app and newest 5 releases; release status mapping, failure detail from release metadata, read-only org tokens): [docs/fly.md](docs/fly.md). Checked by `app/Tests/fly-proof.py` (also a one-off live read with `FLY_TOKEN_FILE`); `app/Tests/fly-capture.py` renders it.

A failed Vercel deploy shows the first error line of its build log, else Vercel's error message (newest 3 per team, last 7 days, cached per deploy for the session, failed reads retried after 10 minutes): [docs/failure-details.md](docs/failure-details.md).

A failed Cloudflare Workers Build or Pages deploy shows the error line from its build log, else Cloudflare's summary (same limits and cache, `FailureReads`; after wrangler's bindings list or its config-diff warning, which print variable values in several layouts, only its own `✘ [ERROR]` lines and an API failure's reason count): [docs/failure-details.md](docs/failure-details.md#cloudflare). Checked by `app/Tests/cloudflare-failure-proof.py`; `app/Tests/cloudflare-failure-capture.py` renders it.

`DeployState` is cached on disk by raw value: never renumber it. `.waiting` (4, a GitHub run held for approval) sorts between ready and building by severity, never polls at 5s and never wobbles the icon; its rules are checked by `app/Tests/waiting-proof.py`.

## Releasing

1. Bump `CFBundleShortVersionString` and `CFBundleVersion` in `app/Project.swift`. Sparkle compares `CFBundleVersion`, so it must go up every release.
2. Commit to `main` and push.
3. Run `app/release.sh`. It builds, signs, notarizes and staples the DMG and writes the appcast.
4. Publish with the `gh release create` command the script prints, using written notes (`--notes-file`) with a full commit SHA for `--target`.
5. Add the release to `site/src/lib/releases-snapshot.json`, commit, push, and deploy the site: `bun run --cwd site deploy`. The deploy also refreshes the version shown on the homepage. If the Wrangler login can see several Cloudflare accounts, the deploy stops and asks which one. Set `CLOUDFLARE_ACCOUNT_ID` to the account that owns the `deployedyet.com` zone (`cf zones list` shows it).

Don't commit or push unless asked.
