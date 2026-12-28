[![CI](https://github.com/itsmesaim/jobRadarAI/actions/workflows/ci.yml/badge.svg)](https://github.com/itsmesaim/jobRadarAI/actions/workflows/ci.yml)

# Candour

Upload a CV, set the markets you actually want, hit **Search jobs**. Candour crawls JSearch (Google for Jobs) and company career boards you add (Greenhouse, Lever, Ashby), scores each listing 1-10 against *that* person's profile (not a generic resume keyword dump), and can download a tailored CV PDF plus cover letter for jobs that are worth applying to.

It learns: star + note a bad rating and similar jobs pick that up. Applications live on a Kanban, not a spreadsheet.

This is a working product for job seekers in any country. Defaults are empty (no Dublin, no one person's stack). Visa/work-auth comes from what the user typed, not from the city they searched.

---

**More detail:** [How it works](guides/how-it-works.md) · [Architecture](guides/architecture.md) · [Project structure and API](guides/project-structure.md) · [Deploy and configure](guides/deployment.md) · [Security](guides/security.md)

---

## What's new

- **Jooble is switched off.** `JOOBLE_ENABLED=true` turns it back on (and then name it in the Privacy and Terms pages again). While off: no Jooble calls, no Jooble option in the app, and jobs saved from Jooble are kept but marked "Short preview only", with the original link and a box to paste the full description. They are not scored automatically and not put in email digests.
- **Email links only do their own job.** An unsubscribe link unsubscribes and cannot sign anyone in.
- **Free credits cannot be left empty.** The free daily and monthly amounts must be at least 1, and saving a note on a user changes nothing else.
- **Job sources are JSearch and company boards.** JobsAPI (Indeed) is gone; Indeed and LinkedIn listings still arrive through JSearch (Google for Jobs), and jobs saved earlier from Indeed are kept.
- **JSearch runs on OpenWeb Ninja** (`OPENWEBNINJA_API_KEY`). Every search covers all of a user's active locations with the main role first; extra roles only use what the day's budget leaves. Free requests are capped at 200 a month, paid requests are off unless the admin allows them, and every request is logged. The admin app has a "Job search usage" page with usage, the request log and the limits.
- **45 built-in company boards** (Greenhouse, Lever, Ashby) are searched for everyone, filtered by the user's countries, with a shared cache and per-search caps.
- **Country picker** with search and Europe, GCC and Americas shortcuts; a nicer first-time setup at `/welcome`; removing a country now works with old saved settings and shows the reason when it fails.
- Tested: 1771 backend tests, 197 frontend tests, type check and build pass.

---

## Stack

**Candour** is a full-stack web app with two parts:

| Layer | Tech | Role |
|-------|------|------|
| **Backend** | FastAPI, Motor (MongoDB), LangChain, FAISS, PyMuPDF | Auth, CV parsing, job crawling, AI rating + calibration, REST API |
| **Frontend** | React 18, TypeScript, Vite, TanStack Query, Zustand, @dnd-kit | Landing page, dashboard, drag-and-drop Kanban, settings, setup wizard, installable app |

The rating engine isn't a one-shot prompt: a cosine-similarity pre-filter skips the LLM entirely for obvious mismatches, FAISS retrieves the most relevant JD chunks instead of truncating long postings, and every rating you correct with a star + note gets pulled back in as calibration context the next time a similar job shows up. Recurring corrections also become rules applied to every rating. Users can see and delete both their feedback and the rules in Settings.

---

## Getting Started

### Prerequisites
- Python 3.11+, Node.js 18+
- MongoDB (local, VPS with auth, or Atlas)
- Ollama running locally, or an API key for Mistral / OpenAI / DeepSeek / xAI
- An OpenWeb Ninja key for JSearch (job search). Without it only company boards are searched. A Jooble key is used only with `JOOBLE_ENABLED=true`
- For PDF downloads on a VPS: a Tectonic binary (not in git) and its package cache, plus `bubblewrap`. By default they are `backend/bin/tectonic` and `backend/.tectonic_cache/`; set `TECTONIC_BIN` and `TECTONIC_CACHE_DIR` to put them elsewhere. Warm the cache once with a throwaway compile. No TeXLive. See comments in `services/pdf_compile.py`.

### Backend
```bash
cd backend
cp .env.example .env
# Edit .env with your Mongo URI, JWT secret, API keys, LLM settings

uv sync
uv run uvicorn main:app --reload
```
API runs at `http://localhost:8000`.

### Frontend
```bash
cd frontend
npm install
npm run dev      # :5173
npm run build     # tsc + vite build
```

Environment variables, the public address, AI billing, the PDF engine paths and the deploy checklist are in [Deploy and configure](guides/deployment.md).

---

## Tests and CI

Backend: `cd backend && uv sync --extra dev && uv run pytest -q` (needs a MongoDB on `MONGO_URI`, default `mongodb://localhost:27017`; each run uses a throwaway database). Frontend: `cd frontend && npm ci && npx tsc --noEmit && npx vitest run && npm run build`. No test calls a paid API and none needs a key or a `.env`. Tests that compile a real PDF skip themselves when `backend/bin/tectonic` is missing. GitHub Actions (`.github/workflows/ci.yml`) runs both on every pull request and push to `main`, with every API key set to empty. Python 3.11 and Node 20.

---

## Read more

| Question | Where |
|----------|-------|
| What does each feature do, step by step? | [How it works](guides/how-it-works.md) |
| How are the services, data and requests laid out? | [Architecture](guides/architecture.md) |
| Where is the code, and what are the API routes? | [Project structure and API](guides/project-structure.md) |
| How do I configure and deploy it? | [Deploy and configure](guides/deployment.md) |
| How are accounts, keys and PDFs protected? | [Security](guides/security.md) |
| What changed lately? | [What's new](guides/whats-new.md) |

---

## Tech Stack

| Category | Technologies |
|----------|--------------|
| **Language & runtime** | Python 3.11+ (backend), TypeScript (frontend) |
| **Backend framework** | FastAPI, Uvicorn, Pydantic v2, pydantic-settings |
| **Auth & security** | bcrypt, PyJWT, email-validator |
| **Database** | MongoDB, Motor (async driver) |
| **AI / LLM** | LangChain, langchain-ollama, langchain-openai, langchain-xai, langchain-anthropic, langchain-community, LangGraph (apply-pack pipeline), FAISS, LangSmith |
| **LLM providers** | Ollama, Grok (xAI), Anthropic Claude, Mistral, OpenAI, DeepSeek. Rating / apply-pack / CV-parse picked separately for cost |
| **CV file parsing** | PyMuPDF (`fitz`) for PDF, `python-docx` for Word, `odfpy` for OpenDocument |
| **Job discovery** | JSearch (OpenWeb Ninja), Greenhouse / Lever / Ashby public feeds |
| **Scheduling** | APScheduler |
| **PDF** | Tectonic (server-side LaTeX compile) |
| **Frontend framework** | React 18, Vite 5, React Router 6 |
| **Frontend state & data** | TanStack Query, Zustand, native `fetch` |
| **Frontend UI** | Hand-rolled CSS design system (spacing/type/radius tokens, light+dark), Lucide React icons, react-hot-toast, @dnd-kit (Kanban drag-and-drop) |
| **Dev tooling** | uv (Python), npm, Ruff (lint), Prettier |
