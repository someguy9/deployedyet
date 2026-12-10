# Build time estimates

A building row reads `building 1:23 · ~40s left`, and with exactly one build the headline reads `Not yet. 1 building, about 40s left.`

- **Math:** `BuildEstimate` in `app/Sources/Models.swift`, pure so `app/Tests/build-estimate-proof.py` can call it. Estimate = median of the project's samples, only with 3 or more. Under 10s left, or past the estimate but under 1.5x (or under 30s over): `almost done`. Further over: `usually 2m` (headline: `usually takes 2m`), never a countdown below zero. Seconds round to 10s steps under a minute, whole minutes above.
- **Elapsed** counts from `Deploy.startedAt`, the same start each client uses for `duration` (Vercel `buildingAt`, Cloudflare build `running_on` / Pages build stage, GitHub earliest run start). The visible `building m:ss` timer still counts from `createdAt`, queue included.
- **Samples:** `Store.buildSamples`, keyed by project id, saved to UserDefaults (`buildSamples`). Each refresh merges ready, non-manual deploys with a positive `duration` from picked projects' `latest`, deduped by deploy id, newest 10 by `createdAt`. Memory is needed because Cloudflare returns only a project's latest build. Production and preview share one list (marked `ponytail:`).
- **Forgetting:** untracking (any change to `selected`) drops that project's samples; `removeAccount` drops its projects' samples, since ids name repos and Workers.
- **Proof:** `app/Tests/build-estimate-proof.py` (logic, headline, learn/forget) and `app/Tests/build-estimate-capture.py` (PNGs of the real menu in every state). VoiceOver text (`about 40 seconds left`, `taking longer than usual, usually 2 minutes`) is set in `DeployRow.accessibilitySummary` and is only refreshed when the row redraws, not every second.
