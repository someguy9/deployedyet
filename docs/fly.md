# Fly.io

`FlyClient` (app/Sources/FlyClient.swift) reads every app in every organization a token can see, each with its newest 5 releases, in one request per refresh.

## API

- `POST https://api.fly.io/graphql`, body `{"query": FlyClient.query}`, header `Authorization: Bearer <token>`. `getJSON` sends a JSON POST when given a `body`; it's still read-only (no mutation).
- `Bearer` works for every token form people paste: `FlyV1 fm2_…` (what `fly tokens create readonly` prints, prefix included), bare `fm2_…`, and user tokens (`fly auth token`). Settings trims surrounding whitespace.
- The query: `organizations { nodes { slug name type apps { nodes { name hostname releases(first: 5) { nodes { id version status description reason createdAt updatedAt user { name } metadata } } } } } }`.
- Use `releases`, not `releasesUnprocessed`: checked live on 2026-12-28, `ReleaseUnprocessed` has no `metadata` (and no `inProgress`), and asking for either fails the whole query with `Field 'metadata' doesn't exist on type 'ReleaseUnprocessed'`. `Release.inProgress` exists but is deprecated, so it isn't asked for; `status` says the same.
- A bad token answers **HTTP 200** with `{"errors":[{"message":"You must be authenticated to view this.","extensions":{"code":"UNAUTHORIZED"}}],"data":null}`. `FlyResponse.organizations()` maps that to `AppError.http(401, .fly)` (the same "rejected the token" as everywhere). Data next to errors is used. Any other error with no data is a `FlyError` ("Fly.io said: …"), not an auth error, so it's retried like a 5xx. Non-2xx statuses go through `getJSON` as for other providers (429 = rate limited).
- `viewer` for a read-only token is a nameless `Macaroon`, so the suggested label is the organization's name: the only one, else the `PERSONAL` one, else the first.
- Pagination: `apps(first: 200)` with `pageInfo { hasNextPage }`. A picked org that comes back without an app list, with an app or an app's releases nulled (a GraphQL error one level down), or with `hasNextPage` is returned as unreachable, so the Store keeps its cached apps and monitoring names it instead of its apps silently vanishing. A picked org that's absent counts as unreachable only when the answer was partial (`errors`, or a null organization node); absent from a clean answer, the token can't see it any more (the user left it, or replaced a user token with a narrower org token), so it's dropped like a Vercel team or Cloudflare account that leaves the list. Otherwise Replace token would fail validation forever. More than 200 apps in one org would need `after` cursors.
- Token link: Settings, README and the site link to Fly's `tokens create readonly` docs, not the personal access tokens page, which makes full-access tokens.

## Mapping

- Organization = team (`teamID` = slug, `team` = name). App = project, id `fly-app:<name>` (app names are unique across Fly.io).
- Release = deploy, always production (Fly has no previews). `commit` holds the version (`v50`), shown where a short SHA would be. `message` is "Deploy by <user>", or Fly's description when it says more than "Release" ("Reverted to version 49 by <user>").
- Status (flyctl sets `running` during the rollout, then exactly one of `complete`, `failed`, `interrupted`):
  - `complete` → ready; `failed` → failed; `interrupted` (Ctrl-C) → canceled.
  - `running` / `pending` → building, unless a newer release exists or it's more than 2 hours old: then canceled. flyctl never closes a release it was killed in the middle of, and that one would otherwise poll at 5s and rock the icon forever.
  - Anything else, or no status → canceled: grey, never polled at 5s, never a notification.
- Timing: `startedAt = createdAt`, `duration = updatedAt − createdAt` for a ready release. The Docker build happens before the release exists, so "building" and "built in" cover the rollout only. Say so in copy.
- URLs: deploy and project both open `https://fly.io/apps/<app>` (what `fly dashboard` opens; don't guess deeper paths). Site: `https://<hostname>`, none when the hostname is missing or empty.
- Failure detail (failed releases only): `metadata.post_deployment_info.error`, first line with text, tidied and capped at 160 by `VercelClient.tidy`; else `reason`. `metadata` is free-form JSON (`{"build_info":{…},"post_deployment_info":{"flyctl_version":"…","error":"…"}}` on real releases, `error` empty on good ones); anything else, including a JSON string of it, decodes to no error and never fails the read.

## Tokens

- Recommend `fly tokens create readonly <org> --expiry 2160h`: read-only, one organization, 90 days. One per organization. A user token works but can do far more than read.
- Expiry isn't reported through the API, so `tokenExpiry` returns unknown without a request and no date is shown. Don't add calls for it.

## Proof

- `app/Tests/fly-proof.py`: wire-shaped fixtures through the real decoder, mapping, failure detail, labels, search, the notification and the real request via a URLProtocol stub. `FLY_TOKEN_FILE=<file> python3 app/Tests/fly-proof.py` instead reads the real API once with that token and prints only counts and states (keep the file 0600 and delete it after).
- `app/Tests/fly-capture.py`: PNGs of the menu with Fly.io rows (building, live, failed with detail, canceled), the Add Account pane with Fly.io picked, and a Fly.io account pane.

## Known limits (review notes, Dec 2026)

- `partial` counts any GraphQL error, however deep. Checked live on Dec 28, 2026: the app's exact query with a `fly tokens create readonly` token returns no `errors`. If Fly ever starts erroring on a field like `user` or `metadata` for org tokens, every missing org becomes unreachable and Replace token fails validation; then count only errors whose `path` stops at `organizations.nodes.<i>`.
- An app whose releases keep erroring makes its org unreachable on every check, which also blocks Replace token for that account. That's deliberate: the alternative silently dropped the app.
- A single release nulled by an error is dropped by `Lossy`, so an older release can show as the newest. Add Account reads with no picks, so a 200+ app org or a partial answer first shows up as unreachable on the first full refresh after picking.
