# Deploying the demo (Render + Neon)

Two Render free Docker web services in Frankfurt, both from this repository:

| Service | Image | Talks to |
|---|---|---|
| `specpilot-api` | `Dockerfile` (FastAPI) | Neon `production`, Groq, Voyage |
| `specpilot-ui` | `ui/Dockerfile` (Streamlit) | the API only (no database, no AI keys) |

Deploys come from GitHub Actions (`deploy.yml`), only for commits on `main` whose CI and Docker
builds passed; Render's own auto-deploy is off. Ingestion never runs on Render.

## 1. Database: Neon `production`
From the dev box, with the `production` connection string in the shell only (not in `.env`,
not in chat):

```powershell
$env:DATABASE_URL = "<Neon production connection string>"
uv run specpilot fetch     # if corpus/raw is missing
uv run specpilot migrate
uv run specpilot load      # parses, stores, embeds 1,765 chunks with Voyage
Remove-Item Env:DATABASE_URL
```

`load` commits per batch and skips chunks already embedded, so it can be re-run after an
interruption. Without a Voyage payment method (3 requests and 10K tokens per minute) it is
slow; with one (the free token allowance still applies) it takes minutes.

## 2. Render
1. Render dashboard → **New → Blueprint** → this repository. It reads `render.yaml` and creates
   both services; `UI_API_TOKEN` is generated and shared between them.
2. Enter the secrets it asks for: `DATABASE_URL` (Neon `production`), `LLM_API_KEY` (Groq),
   `VOYAGE_API_KEY`, and on the UI `SPECPILOT_API_URL` = the API's address
   (e.g. `https://specpilot-api.onrender.com`, shown on the API service page).
3. First deploy: **Manual Deploy → Deploy latest commit** on each service.
4. Check: `<API>/health`, `<API>/api/documents` (12 documents), then the UI address.

## 3. GitHub (automatic deploys)
Repository → Settings → Secrets and variables → Actions:

| Kind | Name | Value |
|---|---|---|
| Secret | `RENDER_DEPLOY_HOOK_API` | API service → Settings → Deploy Hook |
| Secret | `RENDER_DEPLOY_HOOK_UI` | UI service → Settings → Deploy Hook |
| Variable | `API_URL` | API address, no trailing slash |
| Variable | `UI_URL` | UI address, no trailing slash |

From then on every green push to `main` deploys that exact commit to both services, waits until
the API reports it in `/api/info`, and smoke-tests `/health`, `/api/documents` and the UI's
health check. The smoke test asks no question, so it spends no AI quota.

## Limits (public demo)
| Rule | Default | Setting |
|---|---|---|
| Questions per visitor per minute | 3 | `RATE_CLIENT_PER_MINUTE` |
| Questions per visitor per day | 30 | `RATE_CLIENT_PER_DAY` |
| Questions per day, all visitors | 200 | `RATE_GLOBAL_PER_DAY` |

Over a limit the API answers **429** with `Retry-After`; the UI shows the wait. The windows are
in memory (one instance) and reset on restart. The UI passes each visitor's address in
`X-SpecPilot-Client`, trusted only with the shared `UI_API_TOKEN`.

**Which header identifies a visitor** (`CLIENT_IP_SOURCE`, on both services; default
`cf-connecting-ip`). Render doesn't document its proxy headers; Cloudflare sits in front of it.
Observed with `GET /api/whoami` (10 Dec 2026):

| Source | What arrives | Usable? |
|---|---|---|
| `X-Forwarded-For` | `<client>, <Cloudflare edge>, <Render internal 10.x>`; a client's own value is kept in front | first hop forgeable, last hop changes per request |
| `True-Client-IP` | the client; a forged value is overwritten | yes |
| `CF-Connecting-IP` | the client; a request that sends its own is refused by Cloudflare (error 1000) | **yes (default)** |

Re-check with `/api/whoami` if the hosting changes. The global daily cap protects the quotas
whatever this is set to.

**Voyage without a payment method makes answers slow.** Every search embeds the query, an
answer makes 1–5 searches, and the limit is 3 requests per minute, so many answers wait about
a minute and two visitors at once can pass the UI's 2-minute timeout. A payment method lifts
the limit (the free token allowance still applies); then remove `VOYAGE_RPM` / `VOYAGE_TPM`.
The API shares one embedder per process with a query cache, so repeated questions (e.g. the
UI's examples) cost no embedding request.

The free instances sleep after 15 minutes without traffic; the first request then takes
30–60 s (the UI waits up to 60 s to connect).
