# Setup, configuration and deploy

## Environment Variables
Secrets and infrastructure live in `.env`. **Models, prices, credits, free allowance, provider notes and call spacing are set in the Admin panel**, not in `.env`. See `backend/.env.example` for the full list; key ones:

| Variable | Purpose |
|----------|---------|
| `MONGO_URI` / `MONGO_HOST`+`MONGO_USER`+`MONGO_PASSWORD` | Connection (local, VPS-auth, or Atlas) |
| `LLM_PROVIDER` | `ollama`, `xai` (Grok), `anthropic`, `mistral`, `openai`, `deepseek` |
| `*_MODEL`, `RATING_MODEL` | Emergency fallback only, used if the Admin model catalog is empty. Leave them commented out. |
| `RATING_CONCURRENCY` | Jobs rated at once in bulk (default 4). Lower it if your rating provider returns 429s. Mistral is held to 1 regardless. |
| `OPENAI_API_KEY` | **Required for embeddings** (cosine pre-filter, RAG), even if no chat model uses OpenAI |
| `OLLAMA_BASE_URL` / `OLLAMA_MODEL` | Local models, no API bill |
| `GROK_API_KEY` / `XAI_API_KEY` / `GROK_MODEL` | Grok via xAI |
| `ANTHROPIC_API_KEY` / `ANTHROPIC_MODEL` | Claude |
| `MISTRAL_API_KEY` / `MISTRAL_MODEL` | EU-hosted default |
| `JWT_SECRET` | **Required in production** - refuses to start with `DEBUG=false` if weak/default |
| `ADMIN_EMAIL` / `ADMIN_SECRET_PATH` | Required to access the admin panel |
| `FREE_SEARCH_LIMIT` / `FREE_RATING_LIMIT` | Freemium caps (defaults 3 / 10). The AI allowance is in credits (default 100 a day, 1000 a month) and is edited in Admin, AI billing. Old `FREE_*_TOKEN_LIMIT` lines are ignored. |
| `MFA_ENCRYPTION_KEY` | **Required for two-step sign-in.** Fernet key that encrypts TOTP secrets (generation command in `.env.example`). Without it admins cannot use the admin panel. |
| `DEEPSEEK_API_KEY` | Optional. Without it, DeepSeek is hidden from Settings. |
| `LANGSMITH_TRACING` / `LANGSMITH_API_KEY` / `LANGSMITH_PROJECT` | Optional per-call tracing (latency, tokens, errors). CV and job text stay out of traces unless `LANGSMITH_SEND_CONTENT=true`; never set that with real user data. |
| `JOOBLE_API_KEY` / `OPENWEBNINJA_API_KEY` | Job sources (ATS boards need no key; JSearch runs on OpenWeb Ninja and is skipped without its key). JSearch limits are in the admin app under Job search usage: `JSEARCH_MONTHLY_CAP` (free requests, 200), `JSEARCH_MONTHLY_TOTAL_CAP` (free + paid, 1000), `JSEARCH_ALLOW_PAID` (off), `JSEARCH_DAILY_LIMIT` (10 extra-role and manual requests per user a day) are the defaults; `JOOBLE_MONTHLY_CAP` and `EXTRA_CALLS_PER_SOURCE` apply to the other sources |
| `AUTO_CRAWL_INTERVAL_HOURS` / `AUTO_CRAWL_MAX_STORED_PER_CYCLE` | Background crawl + rate cadence (default 12h, 25 new jobs per user per cycle) |
| `SMTP_*` | Optional - password reset + job reminder emails |
| `TECTONIC_BIN` / `TECTONIC_CACHE_DIR` | Where the PDF engine and its package cache live. Empty = `backend/bin/tectonic` and `backend/.tectonic_cache`. **Production sets `/opt/tectonic-app/tectonic` and `/opt/tectonic-app/cache`.** The sandbox mounts them read-only at the same fixed places inside the jail, so nothing else changes. |

## Product name, contact address and domain

They live in one place per side. Backend: `APP_NAME` and `CONTACT_EMAIL` in `backend/.env` (emails, authenticator label, user agents, document footers, FAQ answers). Frontend: `VITE_APP_NAME`, `VITE_CONTACT_EMAIL` and `VITE_APP_DOMAIN` in `frontend/.env` (page titles, logo text, legal pages, sitemap, robots.txt), read through `frontend/src/config.ts`. To rename the product, change those and rebuild. This README, the screenshots and the favicon art are written by hand.

## Switching the public address

The app answers at `jobradar.saimjs.com` and `candourai.saimjs.com` until you retire the old one (the backend allows both in `CORS_ORIGINS` by default). To move to the new address:

1. DNS: add an `A` record for `candour` pointing at the same server as the old name.
2. CloudPanel: add a site for `candourai.saimjs.com` with the same app settings, then issue its SSL certificate. Do the same for the admin host if it has its own name.
3. Backend `.env`: set `FRONTEND_URL=https://candourai.saimjs.com` (every customer email link uses it), `ADMIN_URL=https://admin.candourai.saimjs.com` (admin email links), `CORS_ORIGINS` (keep the old origin until the redirect is live), `APP_NAME=Candour`, `CONTACT_EMAIL`.
4. Frontend `.env`: set `VITE_APP_NAME=Candour` and `VITE_APP_DOMAIN=candourai.saimjs.com`.
5. Rebuild both frontends (`npm run build` and `npm run build:admin`) and restart `jobradar-api`.
6. Add a permanent 301 redirect from `jobradar.saimjs.com` to `candourai.saimjs.com`, so old bookmarks and password-reset links keep working. Then remove the old origin from `CORS_ORIGINS`.

The server folders, PM2 names (`jobradar-api`, `jobradar-frontend`), database name and repo name keep the old name on purpose. Renaming them breaks the deploy script.

## AI billing and credits

Users pay in credits: `ceil(real cost x (1 + margin) / credit value)` per model call, at least 1. Prices per model, the margin, the credit value and the free allowance are in Admin, AI billing. A model with no price is charged at a safe high rate and flagged on the Overview page until you approve a price ("Fetch suggested prices" pulls from a public list, never applied on its own). Each usage row stores the price it was charged at, so later price changes never rewrite history.

## Providers: data notes and call spacing

In Admin, AI models, each provider can have a short data note shown to users next to its models (defaults for DeepSeek and xAI say servers are outside the EU). Each provider can also have a minimum gap between calls in milliseconds (0 = off, 1100 fits a 1 request per second plan). A provider's `Retry-After` on a 429 is honored up to 30 seconds, once. It is off by default (0 ms). It works only inside one uvicorn process: with several workers each keeps its own gap, so run one worker if you rely on it.

## After deploy: smoke tests

Run these once on the new domain, with a throwaway account:
1. `GET /health` returns OK, and `/docs` is not served.
2. Register, log in, upload a CV, see it parsed.
3. Search jobs, see rated jobs with scores.
4. Open a job chat, ask one question, see "Used N credits".
5. Build a CV and cover letter, download the PDF (needs Tectonic and bubblewrap).
6. Settings, Two-step sign-in: turn on, log out, log in with the code, use a recovery code once, turn off.
7. Admin (secret path): log in, finish forced MFA setup, open Overview, AI billing, AI models. Approve prices, press Test on each model, check no model shows "no price".
8. Forgot password mail arrives and a reset link works once. If MFA is on, the reset does not skip the code.
9. Wrong code five times shows the same generic message, then locks for 10 minutes.
10. Server log has no CV text, keys or TOTP secrets.

## Deploy checklist

0. PDF engine: put the Tectonic binary at `/opt/tectonic-app/tectonic` and an empty cache folder at `/opt/tectonic-app/cache`, both readable by the API's Linux user (the cache writable), and set `TECTONIC_BIN=/opt/tectonic-app/tectonic` and `TECTONIC_CACHE_DIR=/opt/tectonic-app/cache` in the server `.env`. The deploy's `git reset --hard` never touches `/opt`, so the binary survives every deploy. **Then fill the cache**: as the API's Linux user, run `cd backend && uv run python scripts/warm_tex_cache.py`. The PDF jail has no network, so a file that was never cached (for example `size11.clo`, which both cover letter templates need) makes the download fail with a 500. The script compiles every built-in template with the network on, then again through the jail with it off, and exits non-zero if any fail. Run it again after a Tectonic upgrade or a template change. Admin health (the LaTeX line) turns red when a template cannot compile offline.
1. Set `MFA_ENCRYPTION_KEY`, `JWT_SECRET`, `ADMIN_EMAIL`, `ADMIN_SECRET_PATH`, `CORS_ORIGINS` for the new domain, and `DEBUG=false` in the server `.env`.
2. Remove `FREE_*_TOKEN_LIMIT` and any `*_MODEL` lines.
3. `uv sync`, build both frontends, restart.
4. Log in as admin first and set up MFA.
5. In Admin: add models and set defaults per job type, approve prices, set provider notes and gaps.

---
