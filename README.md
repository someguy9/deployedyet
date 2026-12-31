<p align="center">
  <img src="app/Resources/Assets.xcassets/AppIcon.appiconset/icon_128x128@2x.png" width="128" height="128" alt="Deployed Yet? app icon">
</p>

<h1 align="center">Deployed Yet?</h1>

<p align="center">A free, open-source Mac menu bar app that answers one question: did it ship?</p>

<p align="center">
  <a href="https://github.com/someguy9/deployedyet/releases/latest"><img src="https://img.shields.io/github/v/release/someguy9/deployedyet?label=release&color=3fb950" alt="Latest release"></a>
  <img src="https://img.shields.io/badge/macOS-14%2B-24292f?logo=apple&logoColor=white" alt="macOS 14 or later">
  <a href="LICENSE"><img src="https://img.shields.io/github/license/someguy9/deployedyet?color=24292f" alt="MIT license"></a>
</p>

<p align="center">
  <a href="https://github.com/someguy9/deployedyet/releases/latest/download/DeployedYet.dmg"><b>Download for macOS</b></a> · <a href="https://deployedyet.com">deployedyet.com</a>
</p>

<p align="center">
  <img src="docs/menu.jpg" width="880" alt="The Deployed Yet? menu, open under its checkmark in the Mac menu bar: 'Yep. All deployed.' above six projects grouped into Today, This week and Earlier, each with its commit, branch and build time.">
</p>

- Add as many Vercel, Cloudflare (Workers and Pages), GitHub Actions and Fly.io accounts as you have, then pick which projects to watch.
- The menu bar shows `?` while something is building, `✓` once it's live and `!` if it broke. It turns amber while building, green for a few minutes after a deploy lands, and red while anything is failing. There are six icon styles, and you can hide the icon until something needs you.
- Each project shows its newest tracked deploy and any older deploys still building or waiting for approval, so concurrent builds remain visible and watchable. Recent unacknowledged failures sit at the top, then builds, then the rest by date. Each row shows the branch, short commit and build time. Failed rows also show provider-reported failure details when available; a failed GitHub Actions row names the job and step that broke, like "test › Run npm test", and a failed Vercel row shows the first error line from its build log, like "src/pages/pricing.astro:12:40 - error astro: expected `,` but instead found `plans`" (or Vercel's error message when the log has none). For Vercel that's one read of the last 200 build log lines from `api.vercel.com`, plus one of the deployment when the log has no error line, made only for the newest three failed deploys per team from the last week and kept until the app quits. A failed Cloudflare Workers Build or Pages deploy shows the error line from its build log too, like "Could not find compiled Open Next config, did you run the build command?", or which step failed when the log has no clear one. That reads the build log from `api.cloudflare.com` (one call for Pages, one per page of the log for Workers, up to 10), for the newest three failed deploys per Cloudflare account from the last week, also once. A failed Fly.io release shows flyctl's error, which comes with the release list at no extra cost.
- Fly.io rows show each app's newest release: its version (`v50`), who released it and how long the rollout took. Fly builds the image before the release exists, so "building" covers the rollout to your machines, not the Docker build. Every Fly.io release is production. One request to `api.fly.io` per check returns every app and its newest five releases.
- A GitHub Actions run held by an environment rule (required reviewers, a wait timer) shows as waiting, with a pause icon and what it's waiting on, like "Needs approval to deploy to production". It doesn't count as building: the icon stays still and polling stays at once a minute. Finding out what it waits on is one extra read call to `api.github.com`, made only while a run is waiting.
- Right-click a failed deployment to acknowledge it or mark it unacknowledged again. Acknowledged failures remain visible and searchable with the Failed filter, but no longer demand attention; new failures still do. Acknowledgements stay on your Mac and are removed with the account.
- Expand a GitHub deployment's workflows to see each run's status and retry attempt, then open that exact run on GitHub. In-progress and failed runs come first, and a failed run shows its failing job and step. The app reads job and step names, never logs. That's one extra read call to `api.github.com` per failed attempt, made only for the newest three failed runs per repo from the last week and kept until the app quits.
- Turn on “Show recent fetched history” to include older completed deployments already fetched for your selected projects. Provider results can be limited, so this is not a complete history; the headline and menu bar still reflect current deployments.
- Search tracked deployment rows by project, team, account, branch, commit, message, failure or waiting detail, workflow name or provider, and combine provider and state filters. Clear resets them; the menu shows the matching count while the headline and monitoring warnings stay global.
- Move through rows with ↑ and ↓, even while typing in search, and press Return to open the selected deploy or ⌥Return to open its site. → and ← show and hide a GitHub row's workflows.
- Collapse project groups in Settings to keep large accounts manageable, or collapse and expand all groups at once. Search reveals matching groups without losing your saved collapsed state.
- Replace an account's token in Settings without removing the account or losing your project picks. The app checks the new token before saving it in Keychain.
- Settings shows when each token expires. A week before, the menu's monitoring status warns and you get one notification, with a shortcut to that account so you can replace the token before checks stop. Once it has expired, the error says so and when. GitHub's expiry comes from a header on calls the app already makes; Vercel and Cloudflare are asked at most every 12 hours, and a token with no expiry shows nothing.
- You can get a notification when a deploy fails (with why, when the provider says), production goes live, a GitHub deploy is waiting on an approval you can give, or a build is stuck: once per build, when it runs twice its usual time and at least 10 minutes over, or for 30 minutes before the project has a usual time ("Building 14m, usually 2m."). Click the bell on a single build to hear when that one finishes.
- Monitoring status in the menu shows each account’s last successful full check, errors and any rate-limit retry countdown, with a Settings shortcut for recovery. Cached deployments stay visible when a check fails. Refresh shows progress and respects the cooldown.
- It checks every 5 seconds while something is building and once a minute otherwise. When it gets rate limited it backs off, and it catches up when your Mac wakes. Opening the menu checks right away, and if you turn on "Check right after I push", a push from your Mac shows up within seconds.

<p align="center">
  <img src="docs/settings.jpg" width="880" alt="Deployed Yet? Settings: an accounts sidebar and one Vercel team's projects, each with a toggle to track it.">
  <br><sub>Pick exactly which projects each account tracks.</sub>
</p>

<p align="center">
  <img src="docs/icon-styles.png" width="400" alt="The six menu bar icon styles, Plain, Circled, Filled, Triangle, Cloud and Dot, in their building, live and failed colors.">
  <br><sub>Six icon styles, in the menu's own colors.</sub>
</p>

## Tokens and privacy

The app only reads, so give each token the smallest set of permissions it'll accept:

| Provider | Token | Permissions |
| --- | --- | --- |
| Vercel | [Account token](https://vercel.com/account/tokens) | Vercel has no read-only tokens yet. Make one per team and give it an expiry date. |
| Cloudflare | [Custom API token](https://dash.cloudflare.com/profile/api-tokens) | Read on Account Settings, Workers Scripts, Workers Builds Configuration (git builds) and Cloudflare Pages |
| GitHub | [Fine-grained token](https://github.com/settings/personal-access-tokens/new) | Read on Actions and Metadata, for the repos you deploy from |
| Fly.io | [Read-only org token](https://fly.io/docs/flyctl/tokens-create-readonly/) | `fly tokens create readonly <org> --expiry 2160h`, one per organization. Paste the whole line, `FlyV1` included. |

Tokens live in your Mac's Keychain, on this device only. They never get written anywhere else or logged, and they're only sent to `api.vercel.com`, `api.cloudflare.com`, `api.github.com` or `api.fly.io` over HTTPS. Removing an account deletes its token.

Each token's expiry date is stored with the account in the app's preferences on your Mac, never the token itself. To learn it, the app reads Vercel's `/v5/user/tokens/current` and Cloudflare's `tokens/verify` at most every 12 hours per account; GitHub's comes from the `github-authentication-token-expiration` header on calls it already makes. Neither needs another permission. Fly.io doesn't report a token's expiry through its API, so a Fly.io account shows no date.

To make the menu fill in instantly, the app caches project names, branches, commit messages, provider-reported failure details, the failing GitHub job and step names, the error line of a failed Vercel or Cloudflare build log, flyctl's error on a failed Fly.io release, and what a waiting GitHub run waits on in `~/Library/Application Support/DeployedYet/`. There's no account to sign up for and no crash reporting. Optional usage analytics is **on by default** in configured release builds and can be disabled in Settings → General → Privacy. Unless you opt out, with a configured build, the app sends a small allowlist of usage events directly to PostHog, using a random installation identifier rather than your account identity. Tokens, project names, repositories, paths, URLs, branches, commit messages, and error text never enter analytics. Turning analytics off discards queued events and removes the local identifier; already-sent events remain in PostHog. PostHog necessarily sees the network address of incoming requests; the app disables location enrichment.

See [Analytics setup](docs/analytics.md) for project configuration, the event catalog, and DAU/retention dashboard recipes. The production capture token is configured. Debug analytics is disabled.

"Check right after I push" is off until you pick a folder. It watches that folder for git pushes by reading only the last line of git's push log (`.git/logs/refs/remotes/`). It never runs git, never reads your code, and sends nothing anywhere; a push just makes the app check sooner.

Updates come through [Sparkle](https://sparkle-project.org). Once a day the app downloads `appcast.xml` from the latest GitHub release, with no tokens and no system profile. A newer version is downloaded in the background, checked against the update key, and swapped in while nothing is building. You can turn this off in General.

## Build from source

You need Xcode and [Tuist](https://tuist.dev) (`brew install tuist`).

```bash
git clone https://github.com/someguy9/deployedyet
cd deployedyet
app/run-menubar.sh
```

That script generates the Xcode project, builds it and launches the app, quitting any copy that's already running first.

`app/Project.swift` signs with my team, so change `DEVELOPMENT_TEAM` to your own team ID before you build (it's in Xcode's Settings, under Accounts). Keeping the signature stable also stops Keychain from asking for permission after every rebuild.

To cut a release, run `app/release.sh`. It builds the universal app signed with Developer ID, packs it into the drag-to-Applications DMG, gets it notarized and stapled, checks that Gatekeeper accepts it, and writes a signed `appcast.xml` for Sparkle. Both land in `app/build/release/`, and both go on the GitHub release. Bump `CFBundleVersion` in `app/Project.swift` every release, since Sparkle only offers a higher build number (the script stops you if you forget). The script also stops if it cannot verify the live appcast, including when offline. Add `--no-notarize` to try everything except Apple's check.

## The website

`site/` is deployedyet.com: Astro and Tailwind, served as static files from a Cloudflare Worker.

You need [Bun](https://bun.sh). The exact version is pinned in `site/package.json`.

```bash
cd site
bun install
bun run dev       # http://localhost:4321
bun run deploy    # build + wrangler deploy
```

The website changelog uses public GitHub release notes. Builds fetch the latest 100 releases and fall back to a checked-in snapshot when offline; opening the page refreshes the notes directly from GitHub without credentials, so newly published releases appear without a redeploy. If that request fails or JavaScript is unavailable, the page labels the saved notes and links to GitHub's complete release history.

## Layout

```
app/    SwiftUI menu bar app (Tuist)
site/   deployedyet.com (Astro, Cloudflare Workers static assets)
```

## Contributing

Bug reports and ideas go in [issues](https://github.com/someguy9/deployedyet/issues). Pull requests are welcome too, but for anything big, open an issue first so we can agree on the approach.

If it saves you a few dashboard refreshes, you can [buy me a coffee](https://buymeacoffee.com/someguy).

## License

[MIT](LICENSE) © 2026 Andy Feliciotti
