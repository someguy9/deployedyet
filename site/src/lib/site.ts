// Single source for what the page says. Keep in step with what the app actually does.

export const SITE = "https://deployedyet.com";
// The DMG keeps one name every release (app/release.sh), so this always downloads the newest version.
export const DOWNLOAD_URL = "https://github.com/someguy9/deployedyet/releases/latest/download/DeployedYet.dmg";
export const REPO_URL = "https://github.com/someguy9/deployedyet";
export const COFFEE_URL = "https://buymeacoffee.com/someguy";

export type Provider = {
  id: "vercel" | "cloudflare" | "githubactions" | "fly";
  name: string;
  tint: string;
  tracks: string;
  token: string;
  tokenUrl: string;
};

export const providers: Provider[] = [
  {
    id: "vercel",
    name: "Vercel",
    tint: "currentColor",
    tracks: "Production and preview deploys for each team, with the branch, commit and build time. A failed row shows the first error line from its build log, or Vercel’s error message when the log has none, or the domain-assignment error.",
    token: "Make one per team and give it an expiry date. Vercel doesn’t do read-only tokens yet, but the app never writes anything.",
    tokenUrl: "https://vercel.com/account/tokens",
  },
  {
    id: "cloudflare",
    name: "Cloudflare",
    tint: "#F38020",
    tracks: "Workers, Workers Builds and Pages on every account the token can see. A git build shows while it runs; a plain wrangler deploy shows up as “just shipped”, since there’s no build to watch. A failed Workers Build or Pages deploy shows the error line from its build log, or which step failed when the log has no clear one.",
    token: "A custom token with Read access to Account Settings, Workers Scripts, Workers Builds Configuration and Cloudflare Pages.",
    tokenUrl: "https://dash.cloudflare.com/profile/api-tokens",
  },
  {
    id: "githubactions",
    name: "GitHub Actions",
    tint: "#2088FF",
    tracks: "Runs are grouped by commit. A failed row names the job and step that broke, like “test › Run npm test”. Expand a row’s workflows to see each fetched run’s status and retry attempt, then open that exact run on GitHub. A run held by an environment (required reviewers or a wait timer) shows as waiting, with what it’s waiting on. Cron jobs and bot runs don’t count.",
    token: "A fine-grained token with Read access to Actions and Metadata on the repos you deploy from.",
    tokenUrl: "https://github.com/settings/personal-access-tokens/new",
  },
  {
    id: "fly",
    name: "Fly.io",
    tint: "#8B5CF6",
    tracks: "Releases for every app in your organizations, with the release version, who released it and how long the rollout took. Fly builds the image before the release exists, so “building” covers the rollout to your machines. A failed release shows flyctl’s error in the row.",
    token: "A read-only token for each organization: run fly tokens create readonly <org> --expiry 2160h and paste the whole line it prints.",
    tokenUrl: "https://fly.io/docs/flyctl/tokens-create-readonly/",
  },
];

export type Feature = { title: string; body: string; tag: string };

/** The bento grid. First item is the big one. */
export const features: Feature[] = [
  {
    tag: "The answer",
    title: "? while it builds. ✓ when it ships. ! when it breaks.",
    body: "The menu bar icon answers the question in the name. It wobbles while anything builds and morphs into the answer when it lands.",
  },
  {
    tag: "Details",
    title: "Keep an eye on one build",
    body: "Building rows show a live timer and, once a project has a few builds behind it, about how long is left. If one hangs well past that, you get one notification. Click the bell on one and you’ll get a notification when it’s done, even if you’ve turned the others off.",
  },
  {
    tag: "Focus",
    title: "Skip the preview noise",
    body: "Previews are tracked by default. If one repo builds previews all day, right-click it and keep it to production.",
  },
  {
    tag: "Quiet",
    title: "Hide it when nothing’s happening",
    body: "Set the icon to show up only while something is building or broken, and it stays out of your menu bar otherwise.",
  },
  {
    tag: "Private",
    title: "Your tokens stay on your Mac",
    body: "They’re stored in the Keychain and only ever sent to Vercel, Cloudflare, GitHub or Fly.io. There’s no server of mine in the middle, and you can read the code to check.",
  },
  {
    tag: "Polite",
    title: "Easy on your API limits",
    body: "It checks every 5 seconds while something’s building and once a minute otherwise. If it gets rate limited it backs off, and it catches up when your Mac wakes.",
  },
];

export const faqs: { q: string; a: string }[] = [
  {
    q: "Is it free?",
    a: "Yes, and the code is MIT licensed. If it saves you a few dashboard refreshes, you can buy me a coffee.",
  },
  {
    q: "Which Macs does it run on?",
    a: "Any Mac on macOS 14 Sonoma or later, Apple Silicon or Intel.",
  },
  {
    q: "Where do my tokens go?",
    a: "Into your Mac’s Keychain. The app sends each one only to its own provider (api.vercel.com, api.cloudflare.com, api.github.com or api.fly.io), and there’s no Deployed Yet? server in between. Optional usage analytics never includes a token or anything about your deploys.",
  },
  {
    q: "Why does Vercel need a full-access token?",
    a: "Vercel lets you limit a token to one team or project, but it has no read-only option yet. Scope yours to a single team and set an expiry date. If Vercel ever adds read-only access, I’ll switch to it.",
  },
  {
    q: "When does it send a notification?",
    a: "When a deploy fails (with why, when the provider says), when a production deploy goes live, when a GitHub deploy is waiting on your approval, once when a build is stuck (well past its usual time, or 30 minutes before a project has one) and once when a token is a week from expiring. You can turn any of them off under Settings → General. Click the bell on a building row to get told when that one finishes, whatever those settings say. You can acknowledge a failure or open the live site right from the notification, and if macOS has notifications turned off for the app, Settings tells you and links to the switch.",
  },
  {
    q: "What happens when my token expires?",
    a: "You hear about it first. Settings shows each token’s expiry date, and a week before, the menu’s monitoring status warns you and you get one notification, with a shortcut to that account so you can replace the token in place. If it does run out, the menu says it expired and when. GitHub, Vercel and Cloudflare all report the date to the token itself, so it needs no extra permission. Fly.io doesn’t report it, so set a calendar reminder for your Fly.io token.",
  },
  {
    q: "Can I clear a failure without hiding it?",
    a: "Right-click a failed deployment and choose Acknowledge failure. It stays visible and in the Failed filter, but stops demanding attention. You can mark it unacknowledged again; a new failure still gets your attention. Acknowledgements stay on your Mac.",
  },
  {
    q: "Why do some Workers say “deployed” but never “building”?",
    a: "When you run wrangler deploy yourself, there’s no build for Cloudflare to report, so the app only sees when it went live. Those Workers say “just shipped” for the first two minutes instead. Workers that build from git (Workers Builds) do show “building”, as long as your token has Read access to Workers Builds Configuration.",
  },
  {
    q: "How does it know how long a build has left?",
    a: "It looks at that project’s last 10 successful builds and takes the middle time. Once a project has three, a building row shows something like “~40s left”. If a build runs well past its usual time, the row says “usually 2m” instead of counting down. Build times stay on your Mac.",
  },
  {
    q: "What about deploys waiting for approval?",
    a: "If a GitHub Actions run is held by an environment rule, like required reviewers or a wait timer, its row says “waiting” with a pause icon and tells you what it’s waiting on. It doesn’t count as building, so the icon stops wobbling and the app goes back to checking once a minute. If you’re someone who can approve it, you get a notification once. Click the bell on it to hear when it finally finishes.",
  },
  {
    q: "I hid the icon. How do I get back to Settings?",
    a: "Open Deployed Yet? again from Spotlight or Finder and Settings pops up.",
  },
];

export const GITHUB_MARK = "M12 .5a12 12 0 0 0-3.8 23.4c.6.1.8-.3.8-.6v-2.1c-3.3.7-4-1.6-4-1.6-.6-1.4-1.4-1.8-1.4-1.8-1-.7.1-.7.1-.7 1.2.1 1.8 1.2 1.8 1.2 1 1.8 2.8 1.3 3.5 1 .1-.8.4-1.3.8-1.6-2.7-.3-5.5-1.3-5.5-6 0-1.3.5-2.4 1.2-3.2-.1-.3-.5-1.5.1-3.2 0 0 1-.3 3.3 1.2a11.5 11.5 0 0 1 6 0C17.3 4.6 18.3 5 18.3 5c.7 1.7.3 2.9.1 3.2.8.8 1.2 1.9 1.2 3.2 0 4.6-2.8 5.6-5.5 5.9.4.4.8 1.1.8 2.2v3.3c0 .3.2.7.8.6A12 12 0 0 0 12 .5Z";

export type ProviderPage = {
  id: Provider["id"];
  slug: string;
  navLabel: string;
  title: string; // <title>, under ~60 characters, leading with the search phrase
  description: string; // meta description, under ~155 characters
  h1: string;
  intro: string;
  points: { head: string; body: string }[];
  steps: string[]; // after "Download the app"; the token step links to the provider's token page
  faqs: { q: string; a: string }[];
};

/** One landing page per provider (/vercel, /cloudflare, /github-actions, /fly). Same rule as the rest: only what the app really does. */
export const providerPages: ProviderPage[] = [
  {
    id: "vercel",
    slug: "vercel",
    navLabel: "Vercel deploy status",
    title: "Vercel Deploy Status in Your Mac Menu Bar | Deployed Yet?",
    description: "A free, open-source Mac menu bar app that shows your Vercel production and preview deploys as they build, go live or fail, across all your teams.",
    h1: "Vercel deploy status, right in your Mac menu bar.",
    intro: "Push, then go back to work. The icon shows a ? while Vercel builds, a ✓ when the deploy is live and a ! when it fails. No dashboard tab to keep refreshing.",
    points: [
      { head: "Production and preview deploys", body: "Every project you pick, with the branch, the short commit, how long it took to build and when it shipped. Building rows show a live timer and about how long is left." },
      { head: "All your teams in one list", body: "Add a token for each Vercel team and their projects end up in the same menu, newest and broken first." },
      { head: "Failures you can act on", body: "A failed build shows the first error line from its log, like a type error with its file and line, in the row and in the notification. No error line in the log? It shows Vercel’s own error message, and a failed domain assignment shows its message or code. Click the row to open that deployment on Vercel." },
      { head: "A notification when it matters", body: "You get one when a deploy fails, when a production deploy goes live and when a build sits stuck in the queue or runs far past its usual time. Click the bell on a building row to hear about just that one." },
      { head: "Quiet previews", body: "If one repo builds previews all day, right-click it and stop tracking its previews. Production keeps showing." },
      { head: "Checks right after you push", body: "Turn on “Check right after I push” and point it at your repos folder. It checks every 5 seconds for a minute after each push, so the ? shows up fast." },
    ],
    steps: [
      "Make a Vercel token for your team and give it an expiry date.",
      "Open Settings, add a Vercel account and paste the token.",
      "Pick the projects you care about. They show up in the menu right away.",
    ],
    faqs: [
      { q: "Does Vercel have a read-only token?", a: "Not yet. You can scope a token to one team and give it an expiry date, so do that; the app warns you a week before it runs out. The app only reads deployments and never writes anything, and you can check the code on GitHub." },
      { q: "Does it show preview deploys?", a: "Yes. Previews are tracked by default, and you can turn them off for any project by right-clicking it in the menu." },
      { q: "Can I track more than one Vercel team?", a: "Yes. Add one token per team. Every team’s projects end up in the same list, and you can collapse each group in Settings." },
      { q: "How often does it check Vercel?", a: "Every 5 seconds while something is building and once a minute otherwise. If Vercel rate limits it, it backs off, and it catches up when your Mac wakes." },
      { q: "Can I see why a Vercel build failed?", a: "Yes. For the newest three failed deploys per team from the last week, the app reads the last 200 lines of the build log once and shows the first line that names an error, in the row and in the failure notification. When the log has no such line, it shows Vercel’s error message instead. Only that line is kept, on your Mac; the log is read from api.vercel.com and goes nowhere else." },
    ],
  },
  {
    id: "cloudflare",
    slug: "cloudflare",
    navLabel: "Cloudflare deploy status",
    title: "Cloudflare Deploy Status in Your Mac Menu Bar | Deployed Yet?",
    description: "Watch Cloudflare Workers, Workers Builds and Pages deploys from your Mac menu bar. Free and open source, with every account your token can see.",
    h1: "Cloudflare Workers and Pages deploys in your menu bar.",
    intro: "See when a Worker or Pages project is building, live or broken without opening the Cloudflare dashboard. One token covers every account it can see.",
    points: [
      { head: "Workers, Workers Builds and Pages", body: "Git builds show while they run, with the branch and commit. Pages deploys and Workers Builds both land in the same list." },
      { head: "wrangler deploy counts too", body: "A plain wrangler deploy has no build for Cloudflare to report, so it shows up as “just shipped” for two minutes when it goes live." },
      { head: "See what broke", body: "A failed Workers Build or Pages deploy shows the error line from its build log, like “Could not find compiled Open Next config, did you run the build command?”, in the row and in the notification. No clear error in the log? It says which step failed, like “Deploy command failed”." },
      { head: "Every account the token can see", body: "Multiple Cloudflare accounts on one token all show up. Add more tokens if your accounts are split up." },
      { head: "Mixed with your other deploys", body: "Track Vercel and GitHub Actions too and every row leads with its provider’s logo, so you can tell them apart at a glance." },
      { head: "Easy on your API limits", body: "It checks every 5 seconds while something is building and once a minute otherwise, and backs off if Cloudflare rate limits it." },
    ],
    steps: [
      "Make a custom Cloudflare API token with Read access to Account Settings, Workers Scripts, Workers Builds Configuration and Cloudflare Pages.",
      "Open Settings, add a Cloudflare account and paste the token.",
      "Pick the Workers and Pages projects you want to watch.",
    ],
    faqs: [
      { q: "Why does a Worker say “deployed” but never “building”?", a: "When you run wrangler deploy yourself, there’s no build for Cloudflare to report, so the app only sees when it went live. Workers that build from git (Workers Builds) do show “building”, as long as your token has Read access to Workers Builds Configuration." },
      { q: "Which permissions does the Cloudflare token need?", a: "Read access to Account Settings, Workers Scripts, Workers Builds Configuration and Cloudflare Pages. Nothing with write access." },
      { q: "Does it work with Cloudflare Pages?", a: "Yes. Pages deploys show their branch, commit and status, and a failed one shows the error line from its build log." },
      { q: "Can I see why a Cloudflare build failed?", a: "Yes, for Workers Builds and Pages. For the newest three failed deploys per account from the last week, the app reads the build log once and shows the line that says what broke, in the row and in the failure notification. When no line stands out, it says which step failed. It needs no extra permission. Only that line is kept, on your Mac; the log is read from api.cloudflare.com and goes nowhere else." },
      { q: "Can I watch more than one Cloudflare account?", a: "Yes. A token that can see several accounts covers all of them, and you can add more tokens." },
    ],
  },
  {
    id: "githubactions",
    slug: "github-actions",
    navLabel: "GitHub Actions status",
    title: "GitHub Actions Status in Your Mac Menu Bar | Deployed Yet?",
    description: "See your GitHub Actions deploy workflows building, passing or failing from your Mac menu bar. Free, open source, grouped by commit.",
    h1: "GitHub Actions runs, grouped by commit, in your menu bar.",
    intro: "If you deploy with GitHub Actions, the icon tells you when a push is still running, when it passed and when a workflow broke.",
    points: [
      { head: "Grouped by commit", body: "Each push is one row. Expand it to see every fetched workflow run, with in-progress and failed runs first." },
      { head: "See what broke", body: "A failed row names the job and step that broke, like “test › Run npm test”, so you know before you open GitHub. Then open that exact run, retry attempt and all, for its logs." },
      { head: "No cron noise", body: "Scheduled runs and bot runs don’t count, so the icon only reacts to your pushes." },
      { head: "Notifications on failure", body: "Get told when a run fails, when a deploy is waiting on your approval, or when a run is stuck waiting for a runner. Click the bell on a running row to hear when just that one finishes." },
      { head: "Read-only token", body: "A fine-grained token with Read access to Actions and Metadata on the repos you deploy from. It stays in your Keychain." },
      { head: "Next to Vercel and Cloudflare", body: "Track your other deploys too and they all end up in one menu, sorted with broken and building stuff first." },
    ],
    steps: [
      "Make a fine-grained GitHub token with Read access to Actions and Metadata on the repos you deploy from.",
      "Open Settings, add a GitHub account and paste the token.",
      "Pick the repos you want to watch.",
    ],
    faqs: [
      { q: "Which permissions does the GitHub token need?", a: "A fine-grained token with Read access to Actions and Metadata, limited to the repos you deploy from." },
      { q: "Does it show scheduled workflows?", a: "No. Cron jobs and bot runs are left out so the icon only reacts to pushes." },
      { q: "Can I see why a workflow failed?", a: "Yes. A failed row names the first job and step that failed, like “build › Run npm test”, and the notification says it too. Expand the row to see each workflow run with its own failing step, then click one to open that exact run on GitHub for its logs. The app reads job and step names only, never logs." },
      { q: "What about environments that need approval?", a: "A run held by required reviewers, a wait timer or another protection rule shows as waiting, with a pause icon and what it’s waiting on. It doesn’t keep the icon wobbling, and if your token’s user can approve it you get a notification." },
      { q: "Does it work with GitHub Enterprise?", a: "It talks to api.github.com, so it works with repos on github.com." },
    ],
  },
  {
    id: "fly",
    slug: "fly",
    navLabel: "Fly.io deploy status",
    title: "Fly.io Deploy Status in Your Mac Menu Bar | Deployed Yet?",
    description: "See your Fly.io app releases rolling out, going live or failing from your Mac menu bar. Free and open source, with a read-only token.",
    h1: "Fly.io deploy status, right in your Mac menu bar.",
    intro: "Run fly deploy, then go back to work. The icon shows a ? while the release rolls out, a ✓ when it’s live and a ! when it fails.",
    points: [
      { head: "Every app in your organization", body: "Each app’s newest release, with its version, who released it and how long the rollout took. Click a row to open the app on Fly.io." },
      { head: "Building means rolling out", body: "Fly builds the image before the release exists, so a Fly.io row starts “building” once flyctl starts updating your machines, and it’s live when the release completes." },
      { head: "See what broke", body: "A failed release shows flyctl’s error, like a health check timeout, in the row and in the failure notification. A deploy you stop with Ctrl-C shows as canceled." },
      { head: "Read-only token", body: "fly tokens create readonly makes a token that can only read one organization. It stays in your Keychain and is only sent to api.fly.io." },
      { head: "One request per check", body: "One read returns every app and its newest five releases, whatever you’ve picked. It checks every 5 seconds while a release rolls out and once a minute otherwise." },
      { head: "Next to your other deploys", body: "Track Vercel, Cloudflare and GitHub Actions too, and every row leads with its provider’s logo." },
    ],
    steps: [
      "Run fly tokens create readonly <org> --expiry 2160h in Terminal for each organization you deploy to.",
      "Open Settings, add a Fly.io account and paste the whole line it prints, FlyV1 and all.",
      "Pick the apps you want to watch.",
    ],
    faqs: [
      { q: "Which token does Fly.io need?", a: "A read-only organization token: fly tokens create readonly <org>. Add --expiry 2160h so it runs out in 90 days. Make one per organization. A personal access token works too, but it can do a lot more than read." },
      { q: "Why doesn’t it show the Docker build?", a: "Fly.io creates the release after the image is built, so the build itself isn’t something the app can see. “Building” covers the rollout to your machines, which is the part where a deploy usually goes wrong." },
      { q: "Will it warn me before my Fly.io token expires?", a: "No. Fly.io doesn’t report a token’s expiry through its API, so Settings shows no date. Set a reminder when you make the token." },
      { q: "Does it show preview deploys?", a: "Fly.io has no previews, so every release counts as production." },
      { q: "What if flyctl gets killed mid-deploy?", a: "Fly.io can leave that release “running” for good. The app treats it as canceled once a newer release shows up or two hours have passed, so the icon doesn’t keep wobbling." },
    ],
  },
];
