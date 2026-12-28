# Token expiry

The app warns a week before an account's token stops working, so monitoring doesn't go quiet without notice.

## Where the date comes from

No provider needs a new token permission for this.

| Provider | Source | Cost |
| --- | --- | --- |
| GitHub | `github-authentication-token-expiration` header on every authenticated response, like `2026-12-24 19:07:53 UTC` (an offset such as `-0800` also parses). Absent when the token never expires. | None: `getJSON` notes it from calls already made (`TokenExpiry.noteGitHub`), per token, in memory. |
| Vercel | `GET /v5/user/tokens/current` → `token.expiresAt`, milliseconds, sent as a number or a numeric string. Missing means no expiry. | One call |
| Cloudflare | `GET /user/tokens/verify` → `result.expires_on`. Account-owned tokens (`cfat_`) fail that one, so it falls back to `/accounts/{id}/tokens/verify` for the account's first Cloudflare account. `status: expired` without a date is unknown. | One or two calls |
| Fly.io | Not reported by the API (the expiry sits inside the macaroon), so `FlyClient.tokenExpiry` returns unknown without a request and nothing is shown. | None |

A failed read is "unknown": it keeps the stored date, shows no error and never marks anything unreachable. A garbage GitHub header is also unknown, not "no expiry".

## When it's read

`Store.checkTokens` runs after every full refresh and right after an account is added. Replacing a token clears the stored date and last-check time, so the full refresh that follows reads the new one.

- GitHub costs nothing, so it's read every time.
- Vercel and Cloudflare are asked at most once every 12 hours per account (`TokenExpiry.recheck`, stamped in `Account.tokenChecked` before the call, so failures count too). Never on the 5s building polls, never for an account in rate-limit cooldown.

`tokenExpires`, `tokenChecked` and `expiryNotified` live on `Account`, which is saved in UserDefaults, so they survive a relaunch. Removing the account removes them.

## The 7-day rule

`TokenExpiry.isSoon`: expires in under 7 days and hasn't yet. Then:

- The menu's monitoring status turns orange ("GitHub token for acme expires in 3 days", or "2 tokens expire soon") and its Open Settings… button goes to that account. The headline, badge and menu bar icon don't change: they answer whether it deployed.
- One notification per token and expiry date (`expiryNotified`), if "A token is about to expire" is on. A new token with a new date can notify again. Clicking it opens Settings on that account.
- Settings shows the line next to Replace Token… in orange. Further out it's secondary ("Token expires Jan 18, 2027"); unknown shows nothing.

Once a token has expired, the existing error path takes over: a 400/401/403 with a stored expiry in the past reads "GitHub token expired on Dec 12. Replace it in Settings." (`AppError.message(tokenExpires:)`). GitHub's rate-limit 403 is turned into a 429 first, so it never reads as expired.

Checked by `app/Tests/token-expiry-proof.py`; `app/Tests/token-expiry-capture.py` renders the Settings pane and the menu.
