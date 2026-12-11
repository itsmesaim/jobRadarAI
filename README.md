[![CI](https://github.com/itsmesaim/jobRadarAI/actions/workflows/ci.yml/badge.svg)](https://github.com/itsmesaim/jobRadarAI/actions/workflows/ci.yml)

# Candour

Upload a CV, set the markets you actually want, hit **Search jobs**. Candour crawls Jooble, Indeed, JSearch (Google for Jobs), and any company career boards you add (Greenhouse, Lever, Ashby), scores each listing 1-10 against *that* person's profile (not a generic resume keyword dump), and can download a tailored CV PDF plus cover letter for jobs that are worth applying to.

It learns: star + note a bad rating and similar jobs pick that up. Applications live on a Kanban, not a spreadsheet.

This is a working product for job seekers in any country. Defaults are empty (no Dublin, no one person's stack). Visa/work-auth comes from what the user typed, not from the city they searched.

---

## Stack

**Candour** is a full-stack web app with two parts:

| Layer | Tech | Role |
|-------|------|------|
| **Backend** | FastAPI, Motor (MongoDB), LangChain, FAISS, PyMuPDF | Auth, CV parsing, job crawling, AI rating + calibration, REST API |
| **Frontend** | React 18, TypeScript, Vite, TanStack Query, Zustand, @dnd-kit | Landing page, dashboard, drag-and-drop Kanban, settings |

The rating engine isn't a one-shot prompt: a cosine-similarity pre-filter skips the LLM entirely for obvious mismatches, FAISS retrieves the most relevant JD chunks instead of truncating long postings, and every rating you correct with a star + note gets pulled back in as calibration context the next time a similar job shows up.

---

## System Architecture

### High-Level Overview

A React SPA talks to a FastAPI backend, which orchestrates MongoDB, two job-board APIs plus company career-board feeds, and a **three-purpose LLM catalog** via LangChain so you can cut cost: cheap/local for bulk rating, stronger for apply-pack CVs, separate for CV parsing. Switch independently in Settings.

Supported providers: **Ollama** (local, free), **Grok (xAI)**, **Anthropic Claude**, Mistral (EU default), OpenAI, DeepSeek. A model only shows if its API key (or Ollama) is on the server. Typical cost split: Ollama for rating hundreds of jobs, Grok or Claude for the few apply-pack PDFs.

```mermaid
flowchart TB
    subgraph Client["Frontend - React SPA (Vite)"]
        Pages["Pages: Landing · Login · Dashboard · Kanban · Settings · Admin"]
        State["Zustand (auth) + TanStack Query (server state)"]
        Fetch["fetch()-based API client + JWT interceptor"]
    end

    subgraph Backend["Backend - FastAPI"]
        Routes["Routes: auth · cv · crawler · jobs · users · admin"]
        Deps["JWT auth dependency"]
        subgraph Services["Service Layer"]
            CVParser["cv_parser.py"]
            Rating["rating.py - prefilter + RAG + calibration"]
            Vectorstore["vectorstore.py - FAISS chunk/retrieve"]
            ApplyPack["apply_pack.py + apply_pack_graph.py (LangGraph) + cv_latex_boilerplate.py + pdf_compile.py"]
            Crawlers["jooble_crawler.py · jobsapi_indeed_crawler.py · ats_boards_crawler.py"]
            Scheduler["scheduler.py - auto crawl + rate, apply reminders"]
            LLM["llm.py + ai_models.py - catalog + keys"]
        end
        Security["core/security.py - bcrypt + JWT"]
    end

    subgraph Data["Data Layer"]
        MongoDB[("MongoDB<br/>users · jobs")]
    end

    subgraph External["External Services"]
        Jooble["Jooble API"]
        JobsAPI["JobsAPI (Indeed)"]
        ATS["Greenhouse / Lever / Ashby boards"]
        Ollama["Ollama (local, free)"]
        LLMs["Ollama / Grok / Claude / Mistral / OpenAI / DeepSeek"]
        Tectonic["Tectonic binary (server-side PDF)"]
    end

    Pages --> State --> Fetch
    Fetch -->|"REST + Bearer JWT"| Routes
    Routes --> Deps --> Security
    Routes --> Services
    Services --> MongoDB
    CVParser --> LLM
    Rating --> Vectorstore
    Rating --> LLM
    ApplyPack --> LLM
    ApplyPack --> Tectonic
    Crawlers --> Jooble & JobsAPI & ATS
    Scheduler --> Crawlers
    Scheduler --> Rating
    LLM --> Ollama & LLMs
```

### Data Model

Jobs live in one shared MongoDB collection, but are not deduplicated across users, each user's crawl inserts its own job document (scoped by `crawled_by`), even for an identical URL another user already has. Per-user data (ratings, feedback, Kanban status, hidden flag) is embedded on that document keyed by `{user_id}`.

```mermaid
erDiagram
    USERS {
        ObjectId _id PK
        string name
        string email UK
        string password_hash
        object cv "raw_text + structured + cv_embedding"
        object preferences
        string about_me "user notes, never overwritten by CV parse"
        string about_me_from_cv "parsed summary, refreshed on upload"
        list showcase_projects "flagship work to lead tailored CVs"
        object skill_overrides
        object usage "search/rating/token/apply-pack counters"
    }

    JOBS {
        ObjectId _id PK
        string title
        string url_hash UK
        string full_text
        string source
        object jd_embedding "cosine pre-filter"
        object jd_chunks "FAISS chunks for RAG retrieval"
        object ratings "ratings.{user_id}"
        object rating_feedback "rating_feedback.{user_id}: stars + comment"
        object apply_pack_cache "apply_pack_cache.{user_id}: pack + PDFs content"
        string status_per_user
        bool hidden_per_user
    }

    USERS ||--o{ JOBS : "rates, tracks, and calibrates against via embedded fields"
```

**`ratings.{user_id}`**: `score`, `matched_strengths`, `gaps`, `verdict`, `auto_reject`, `structural_mismatch`, `tailoring_tips`, `rated_at`.

**`rating_feedback.{user_id}`**: `stars` (1-5), `comment` (LLM-cleaned), `created_at`: surfaced back into the rating prompt the next time a similar job is rated.

**`status_{user_id}`**: `NEW` then `SAVED` then `HALF_APPLIED` then `APPLIED` then `FOLLOWUP` then `INTERVIEWING` then `OFFER` / `REJECTED`.

### Sequence: Job Discovery, Rating & Calibration

```mermaid
sequenceDiagram
    actor User
    participant FE as React Frontend
    participant API as FastAPI
    participant Crawler as Job Crawlers
    participant DB as MongoDB
    participant Rating as rating.py
    participant Vec as vectorstore.py (FAISS)
    participant LLM as Rating LLM

    User->>FE: Click "Search jobs"
    FE->>API: POST /crawler/search (JWT)
    API->>API: Check search + token quota
    par Parallel crawl
        API->>Crawler: crawl_jobs_for_user_jooble()
        API->>Crawler: crawl_jobs_for_user_jobsapi()
        API->>Crawler: crawl_jobs_for_user_ats_boards()
    end
    Crawler->>DB: Dedupe by url_hash, skip short JDs, insert new

    FE->>API: POST /jobs/rate-all (background)
    loop Each unrated job
        Rating->>DB: Load user CV + job
        Rating->>Rating: Embedding pre-filter (cosine similarity)
        alt Low similarity
            Rating->>DB: Cheap graduated low score (no LLM call)
        else
            Rating->>Vec: Retrieve most relevant JD chunks + user's similar past-rated jobs
            Vec-->>Rating: Ranked chunks + calibration context (past stars/comments)
            Rating->>LLM: Full rating prompt (CV + about_me + calibration + JD chunks)
            LLM-->>Rating: score, strengths, gaps, verdict, tailoring_tips
        end
        Rating->>DB: Set ratings.{user_id}
    end

    User->>FE: Rate the rating (stars + note)
    FE->>API: POST /jobs/{id}/rating-feedback
    API->>DB: Set rating_feedback.{user_id} (feeds the next similar rating)
```

---

## How It Works

### 1. Authentication
Email and password, bcrypt-hashed, with JWT sessions that last 7 days. `token_version` invalidates old tokens after a password change. Users can add a 6-digit authenticator code (TOTP) in Settings, and admins must have one. Every protected route resolves the user from the Bearer token.

### 2. CV Upload & Parsing
Accepts PDF, Word (`.docx`), OpenDocument (`.odt`), plain text, and LaTeX (max 5MB, format detected from the file extension since browsers send inconsistent MIME types for the less common ones). PyMuPDF/`python-docx`/`odfpy` extract raw text depending on format, no API call for extraction itself. Contact details (email/phone) are redacted before the text goes to the LLM; the LLM returns structured JSON (skills grouped by category, experience, projects with live-deploy/repo links, education, portfolio/GitHub/LinkedIn links, only ever extracted if actually written in the CV, never invented); the real contact info is spliced back in locally. Both raw text and structured data are saved on the user document. On upload, Settings fields that overlap with the parse (`primary_role`, `preferred_locations`, `key_skills`) are auto-filled. `about_me` (the user's own notes) is never overwritten. A separate `about_me_from_cv` holds the parsed summary and refreshes on each upload. `key_skills` is capped to a short search list (the full categorized CV skills still feed rating). Settings then Flagship work lists parsed projects and jobs so the user can tick what tailored CVs should lead with. Every URL from a CV is validated against a strict http(s) pattern before it goes into a LaTeX `\href{}`.

### 3. Preferences & About Me
Settings (tabs: Profile & CV, Job search, AI & usage, Account. Notification and Data & privacy sections sit inside those tabs) captures target roles, locations, experience, work mode, salary floor, key skills, nationality, visa/permit, work authorization, flagship projects, timezone, and `about_me`. Empty location/role prefs do **not** fall back to Dublin or "Full Stack". Timezone defaults to the browser (UTC if missing). `about_me` and rating-feedback comments go through `text_cleanup.py` on save. Nationality + visa status feed sponsorship/visa auto-reject: the LLM reasons per nationality/country pair, no Ireland-only table. Search location is not treated as work authorization (searching Germany does not claim a German visa).

### 4. Job Discovery
`POST /crawler/search` runs **Jooble**, **JobsAPI (Indeed)**, **JSearch** (Google for Jobs, optional) and the **company ATS boards** in parallel. JSearch is on a small metered plan, so each search makes at most `JSEARCH_MAX_CALLS` calls and the whole app stops at `JSEARCH_MONTHLY_CAP` calls a month (counted atomically in Mongo, shown in Admin); with no `JSEARCH_KEY` it is skipped. Jobs older than 14 days are dropped. ATS boards are Greenhouse, Lever and Ashby feeds the user adds in Settings (a board URL or `ats:slug`, up to 40); they need no API key. Every job is deduplicated by SHA-256 of its URL, scoped per user. A background scheduler also crawls and rates for each user every 12 hours (`AUTO_CRAWL_INTERVAL_HOURS`, at most 25 new jobs per user per cycle, split across the sources) and emails apply reminders for high scores when SMTP is set. You can also paste a job description directly (**Paste JD**): paste the whole job page and the title, company, location, pay and any visa-sponsorship wording are filled in for you (`services/jd_extract.py`). Regex rules run first and cost nothing; the LLM is only asked for title and company when the rules miss them and the user still has token quota. Pasted text is treated as untrusted: it is fenced in every LLM prompt, extracted values are capped and stripped of control characters, and only http(s) links are ever rendered as links.

### 5. AI Rating, prefilter, RAG, and calibration
- **No LLM call** for a missing CV or too-short JD text (score 0, not billed). Salary is ignored unless the user turns on "Use my minimum salary when rating" in Settings; then the minimum goes into the prompt as a soft constraint and only jobs that state clearly lower pay lose points.
- **Cosine pre-filter**: jobs with similarity below 0.18 get a cheap graduated score (1-4), no LLM call. Embeddings always come from OpenAI, whichever provider rates.
- **RAG chunk retrieval** (`services/vectorstore.py`): long JDs are chunked and FAISS retrieves the chunks most relevant to the candidate, instead of naive truncation losing tail content.
- **Calibration**: the user's own past-rated similar jobs (including any star rating + comment they left) are retrieved and injected into the prompt, so the LLM stays consistent with corrections made before.
- **Structured output**: `JobRating` Pydantic model, `score`, `matched_strengths`, `gaps`, `structural_mismatch`, `verdict`, `auto_reject`, `tailoring_tips`.
- **Sponsorship/visa reasoning**: the candidate's nationality, visa/permit status, and work authorization are reasoned about together against the job's country and stated sponsorship policy, using the LLM's own general knowledge, no fixed per-country rule table, and auto-rejects with score ≤ 2 when the candidate can't legally work there without sponsorship the JD says isn't offered.
- **Essential-gap score cap**: enforced as a hard post-processing rule (not just a prompt instruction), 2+ gaps tagged `[Essential]` clamps the score to 6 regardless of what the LLM returned, so a listing with multiple must-have skills the candidate is missing can't slip through as a strong match.
- **Rate limits**: a 429 from the provider is retried up to 5 times, waiting 4, 8, 16 and 32 seconds (or the wait the provider asks for). Bulk rating runs `RATING_CONCURRENCY` jobs at once, but Mistral is capped at 1 through `PROVIDER_CONCURRENCY_CAP` in `rating.py` because its limits are strict. A job that still fails is saved as score 0 with a "Rating failed" verdict, is not billed, and is picked up again by the next rate-all.
- **Rate the rating**: every job's detail view has an always-visible star (1-5) + comment panel, feeding directly into the calibration loop above.

### 6. Apply Packs (premium)
Two ways to turn a rated job into an application, from a job's chat, gated by daily quota and AI token quota. Below a score of 6 the build asks for confirmation first (the API answers `LOW_SCORE_CONFIRM` until the caller confirms):

- **Build / download apply pack**: streams progress over SSE through a LangGraph pipeline, **draft** (tailor from MASTER CV) then **ATS critique** (structured issues, each tiered R1/R2/R3 and owned by drafter/humanizer/user) then **revise once** only for R1/R2 drafter-owned issues (R3/humanizer-owned go straight to the humanizer brief; user-owned surface as "Needs your input", no revision spent) then **humanize** (strip AI-tell wording, facts locked; reverts to the pre-humanize draft if a deterministic integrity check catches a bullet/number/fact drift, or if the pass times out). Each LLM call is capped at 5 minutes; an ATS timeout still ships the draft, marked **Unaudited**. Generation runs in a background task: closing the tab does not cancel it. Server compiles CV + cover-letter PDFs with a **Tectonic** binary at `backend/bin/tectonic` (gitignored; install on the VPS, warm `.tectonic_cache/`). No Overleaf on the user side.
 , Templates: Settings offers three CV presets (Classic, Compact, Technical), per-section on/off toggles for the built-in presets, and an optional custom LaTeX template. Custom templates are checked for shell-escape and file-read commands before use (`latex_template_safe.py`).
 , CV: per-role XYZ bullets only where a real metric exists in that MASTER CV bullet; flagship projects from Settings lead Key Projects when those names exist on the CV; fake measured-by clauses are stripped in code; em dashes are stripped (they read as AI-default).
 , Cover letter: 4 parts (strongest match, concrete examples, Essential gaps named-then-pivoted, specific close). Preferred gaps the JD leans on still get one acknowledgment if a tailoring tip asked for it. Body is real paragraphs, not one run-on sentence.
 , Cache is **not** a 12-hour TTL. It stays until this job is re-rated or the CV is replaced. Rebuild **CV**, **letter**, or **both**, with an optional note ("lead with X, mention AWS as learning"). CV-only / letter-only is one LLM call on the existing pack, merges the prior build's Unaudited/Humanizer-fallback/Needs-your-input flags forward instead of clearing them, and does not burn another daily pack. Rebuild both does.
 , Quality flags (**Unaudited**, **Humanizer fallback**, **Needs your input**) persist on the job and show in job chat's Tools panel on reload, not just right after a build.
- **Copy apply pack**: zero extra LLM for the handoff doc (fit + MASTER CV + JD + LaTeX boilerplate) to paste into your own ChatGPT/Claude/Grok.

### 7. Job Chat & MASTER CV editing
Every job has its own chat (`/jobs/:id`), fenced to that role plus product FAQ, not a free-form assistant:
- **Rating Q&A**: why this score, gaps, next steps, straight from the stored rating, no LLM needed for the initial summary.
- **Build / rebuild the apply pack** from a chat phrase ("make a CV and cover") or the Tools panel; downloads land back in the same reply.
- **Employer form questions**: paste them in, get draft answers grounded in the MASTER CV.
- **Paste a JD to add a new job** without leaving the conversation (Tools then Paste JD then new job), then it opens straight into that job's own chat.
- **Jobs rail**: switch between recent jobs from the same Tools panel; the panel remembers per-job Run steps and quality flags.
- **MASTER CV propose / confirm**: mention a project, role, or skill in plain language ("I worked as X at Y", "add Rust as a skill") and chat proposes the exact addition as a card, **Edit** the fields, **Accept into MASTER CV**, or **Keep chat-only** to dismiss it. Nothing is written until you Accept.

### 8. Freemium & Admin
Quotas are enforced on the server with atomic Mongo increments: searches (3 a day), ratings (10 a day, reserved before the model call and refunded if it fails), CV parses (3 a day), apply packs (1 a day) and AI credits (100 a day and 1000 a month by default, edited in Admin). Daily limits reset in the user's own timezone. The admin panel (`/{ADMIN_SECRET_PATH}/`) lists users, sets per-user overrides, grants temporary or permanent full access, manages models, prices and provider notes, and shows platform-wide AI cost. Admins bypass the limits and must use two-step sign-in. Models whose provider has no API key on the server are hidden from Settings.

### 8b. Support & announcements
Users send bug reports, questions and credit requests from inside the app (`POST /support/messages`, 5 a day, stored in `support_messages` with the user's id, name and email so we can reply); admins read them in the admin panel. Admins can also post short announcements (downtime, new features) that users dismiss one by one (`GET /announcements`).

### 9. Kanban & Freshness
Each job carries a per-user pipeline status. Dashboard shows relative post/crawl time ("2d ago"); Kanban gives desktop drag-and-drop and a mobile tabbed view.

### 10. Notifications
A small bell in the navbar, not a full notification history, computed live from signals that already exist rather than a separate stored event log: top matches ready to apply to, stale follow-ups, and new AI models added to the admin-managed catalog since you last checked (`GET /users/notifications`, `POST /users/notifications/seen` and `/dismiss`).

### 11. Privacy & Data Rights
Settings then Data & privacy: a live inventory of what's stored, a full JSON export (`GET /users/data-export`), CV-only deletion, and full account deletion (hard delete of the user doc + every job they crawled, password re-entry required). The Privacy Policy names every third party data actually goes to (Jooble, JobsAPI, JSearch, your configured LLM provider, MongoDB) and states retention/rights. CV parsing and job rating default to Mistral, an EU-hosted provider, and the app itself is hosted on EU infrastructure, CV/JD content doesn't leave the EU for processing by default. Users can opt into OpenAI or DeepSeek per model (CV parsing / rating independently) from an admin-managed catalog in Settings; doing so sends that data outside the EU to that provider instead, and is treated as a consent action (confirmed in the UI, timestamped server-side). Server logs auto-rotate within 30 days (`pm2-logrotate`). **Not legal advice**: known gap: no formal DPA on file with any LLM provider.

---

## Project Structure

```
JobRadar/
├── backend/
│   ├── main.py                        # FastAPI app, scheduler, LangSmith wiring
│   ├── config.py                      # Env settings - LLM providers, quotas, JWT
│   ├── database.py                    # MongoDB connection (Motor)
│   ├── deps.py                        # JWT auth dependency
│   ├── core/
│   │   ├── security.py                # bcrypt + JWT
│   │   └── rate_limit.py              # In-memory brute-force limiter for auth routes
│   ├── models/user.py                 # Auth-related Pydantic schemas
│   ├── routes/
│   │   ├── auth.py                    # Register, login, password reset
│   │   ├── cv.py                      # Upload / get / delete CV
│   │   ├── crawler.py                 # Manual search, crawl status
│   │   ├── jobs.py                    # List, rate, rating-feedback, apply-pack, cleanup
│   │   ├── users.py                   # Preferences, skill overrides, data export/deletion
│   │   └── admin.py                   # Secret-path admin panel
│   ├── skills/                        # ai-tells, ats_critic_prompt, humanizer_prompt (loaded by skill_prompts.py)
│   ├── scripts/
│   │   └── diagnose_matching.py       # Why a user sees few or no matches (run on the server)
│   └── services/
│       ├── llm.py                     # Main + rating LLM split (ollama/openai/xai/mistral)
│       ├── cv_parser.py                # PDF → text → structured JSON, PII redaction
│       ├── rating.py                  # Prefilter + RAG + calibration + brief/roast
│       ├── calibration.py             # Distils rating feedback into standing notes applied to every rating
│       ├── vectorstore.py             # FAISS chunking/embedding/retrieval helpers
│       ├── text_cleanup.py            # LLM cleanup for about_me / feedback text
│       ├── apply_pack_graph.py        # LangGraph: draft → ATS critique → revise (R1/R2 only) → humanize
│       ├── apply_pack_backstops.py    # Deterministic checks: dashes, bullet/number drift, cover fields
│       ├── apply_pack.py              # Streams the graph, packages PDFs, partial CV/letter regen
│       ├── job_chat.py                # Per-job chat: fencing, refuse off-topic, MASTER CV propose/edit
│       ├── faq_rag.py                 # Product-question FAQ (canned + retrieve, no LLM)
│       ├── skill_prompts.py           # Loads backend/skills/*.md, appends to system prompts
│       ├── cv_latex_boilerplate.py    # LaTeX CV/cover-letter templates, URL validation
│       ├── latex_template_safe.py     # Rejects custom LaTeX templates with shell-escape/file-read commands
│       ├── pdf_compile.py             # Tectonic subprocess wrapper, page-count check
│       ├── ai_models.py               # Admin-managed catalog per purpose (rating/apply_pack/cv_parsing)
│       ├── job_dedup.py               # URL hashing + content-fingerprint dedup
│       ├── jd_text.py                 # Incomplete-JD detection, URL enrichment
│       ├── jd_extract.py              # Title/company/pay/visa extraction from pasted pages (rules, LLM fallback)
│       ├── url_fetch.py               # SSRF-safe server-side JD URL fetch
│       ├── prompt_safety.py           # Fences untrusted JD/CV text before it hits an LLM prompt
│       ├── limits.py                  # Search/rating/token quotas + admin overrides
│       ├── ai_usage.py                # Per-user token tracking + platform summary
│       ├── scheduler.py               # Auto crawl + rate every 12h, apply reminders (respects limits)
│       ├── user_time.py               # Per-user timezone and local-day helpers (quota resets, reminders)
│       ├── email.py / job_reminders.py
│       ├── jooble_crawler.py / jobsapi_indeed_crawler.py
│       └── ats_boards_crawler.py      # Greenhouse / Lever / Ashby public feeds
├── frontend/
│   └── src/
│       ├── pages/
│       │   ├── Landing.tsx / Login.tsx / ForgotPassword.tsx / ResetPassword.tsx
│       │   ├── Dashboard.tsx          # Jobs, quotas, search, rate, Paste JD
│       │   ├── JobChatPage.tsx        # Per-job chat: rating Q&A, build/rebuild pack, MASTER CV propose/edit, Jobs rail
│       │   ├── Kanban.tsx             # Shown as "Track" in the nav
│       │   ├── Settings.tsx           # CV, flagship work, prefs, privacy, skill overrides
│       │   ├── Admin.tsx
│       │   └── Privacy.tsx / Terms.tsx / Cookies.tsx
│       ├── components/
│       │   ├── JobCard.tsx / JobDetailModal.tsx / ScoreBadge.tsx / StarRating.tsx
│       │   ├── RejectReasonModal.tsx / RadarSweep.tsx / FaqRichText.tsx / FlowDiagram.tsx / Reveal.tsx
│       │   ├── NotificationBell.tsx / CvHistoryBell.tsx
│       │   ├── SetRatingModelModal.tsx / RatingProviderConfirmModal.tsx / RequestModelModal.tsx
│       │   ├── ManualJDModal.tsx / WelcomeModal.tsx / LimitContactModal.tsx / Modal.tsx (Overlay)
│       │   ├── ProgressBar.tsx / StatTile.tsx      # shared dashboard/admin primitives
│       │   └── Navbar.tsx (top bar + mobile bottom tabs) / AuthPageShell.tsx / LegalShell.tsx / ThemeToggle.tsx / Logo.tsx
│       ├── hooks/                     # useIsMobile, useStores (Zustand auth)
│       ├── utils/                     # profileCompleteness (Dashboard gating + Settings), jobLabels, theme, time
│       └── api/                       # fetch-based client + API helpers
├── README.md
```

---

## API Overview

| Method | Endpoint | Purpose |
|--------|----------|---------|
| POST | `/auth/register` / `/auth/login` | Create account / log in, get JWT |
| POST | `/auth/forgot-password` / `/auth/reset-password` | Password reset flow (no email enumeration) |
| POST | `/auth/change-password` | Change password while logged in |
| GET | `/auth/me` | Current user profile |
| POST/GET/DELETE | `/cv/upload`, `/cv/me` | Upload (PDF/DOCX/ODT/TXT/TeX), fetch, delete parsed CV |
| GET/PATCH | `/users/preferences` | Get/update search preferences + about_me |
| GET | `/users/faq` | Product FAQ list, or ranked answers with `?q=` (no LLM) |
| GET | `/users/ai-models` | Active model catalog for the Settings picker (`purpose=rating\|apply_pack\|cv_parsing`) |
| POST | `/users/rating-model-request` | Ask an admin for a model outside the catalog |
| POST | `/users/calibration-notes/regenerate` | Rebuild the standing calibration notes from rating feedback |
| GET/PUT/DELETE | `/users/cv-latex-template` (+ `/sample`) | Read, save, or remove a custom LaTeX CV template |
| POST/GET/DELETE | `/users/skill-overrides[/{skill}]` | Per-skill candidate knowledge overrides |
| GET | `/users/data-summary` / `/users/data-export` | What's stored / full JSON export |
| GET/POST | `/users/notifications`, `/notifications/seen`, `/notifications/dismiss` | Notification bell feed / mark seen / dismiss |
| DELETE | `/users/account` | Permanently delete account + all jobs |
| POST | `/crawler/search` | Run job discovery (Jooble + JobsAPI + ATS boards) |
| GET | `/crawler/status` | Crawl stats + quota fields |
| GET | `/jobs` | List jobs (filters; `kanban=true` for pipeline board) |
| GET | `/jobs/{id}` / DELETE `/jobs/{id}` | Fetch or delete one job |
| GET | `/jobs/apply-packs` | Jobs with a currently ready apply pack (recent history, paged) |
| POST | `/jobs/rate-all` | Rate all unrated jobs (background) |
| POST | `/jobs/{id}/rate` | Re-rate a single job |
| POST | `/jobs/{id}/rating-feedback` | Star rating (1-5) + comment on a job's AI rating |
| POST | `/jobs/parse-text` | Read title, company, location, pay and visa hints from a whole pasted job page. Rules first (free); one small LLM call only if title or company is still missing |
| POST | `/jobs/manual` | Add & rate a pasted JD (also the paste-JD-from-chat endpoint). Fields are length-capped and the URL must be http(s) |
| POST | `/jobs/fetch-url` | Server-side JD URL fetch (SSRF-guarded) |
| GET | `/jobs/{id}/brief` | Zero-LLM handoff doc (fit summary + CV + JD + LaTeX boilerplate) to paste into your own AI chat |
| GET | `/jobs/{id}/apply-pack` | Generate tailored CV + cover letter (SSE) through the draft → ATS → revise? → humanize graph. Cached until re-rate or CV change. `?regenerate=true`, optional `part=cv\|cover` + `note=` |
| GET | `/jobs/{id}/apply-pack/cv.pdf` | Download the compiled tailored CV PDF (requires a prior apply-pack generation) |
| GET | `/jobs/{id}/apply-pack/cover-letter.pdf` | Download the compiled cover-letter PDF |
| PATCH | `/jobs/{id}/status` | Update Kanban status |
| POST/DELETE | `/jobs/cleanup/preview`, `/jobs/cleanup` | Preview/delete jobs by filter (current user) |
| GET/POST | `/jobs/{id}/chat` | Per-job chat thread: rating Q&A, build-pack trigger, form answers, MASTER CV propose |
| POST | `/users/cv/projects` / `/users/cv/experience` / `/users/cv/skills` | Accept a MASTER CV addition proposed in job chat |
| GET/POST/PATCH/DELETE | `/{ADMIN_SECRET_PATH}/ai-models` | Manage the per-purpose (rating/apply_pack/cv_parsing) model catalog |
| GET/PATCH/DELETE | `/{ADMIN_SECRET_PATH}/users[...]` | List, adjust access (`/access`), suspend (`/suspend`), set model (`/model`), delete users |
| GET | `/{ADMIN_SECRET_PATH}/usage/{user_id}` | Raw AI usage for one user (admin) |
| GET | `/{ADMIN_SECRET_PATH}/ai-summary` | Platform-wide AI token/cost summary |
| POST | `/{ADMIN_SECRET_PATH}/jobs/cleanup` | Admin: delete jobs for any user, scoped to `crawled_by` |

---

## Getting Started

### Prerequisites
- Python 3.11+, Node.js 18+
- MongoDB (local, VPS with auth, or Atlas)
- Ollama running locally, or an API key for Mistral / OpenAI / DeepSeek / xAI
- Jooble + JobsAPI API keys (for job search)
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

### Environment Variables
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
| `LANGSMITH_TRACING` / `LANGSMITH_API_KEY` / `LANGSMITH_PROJECT` | Optional per-call tracing (latency, tokens, errors). Set `LANGSMITH_HIDE_IO=true` to keep CV and job text out of traces. |
| `JOOBLE_API_KEY` / `JOBSAPI_KEY` / `JSEARCH_KEY` | Job sources (ATS boards need no key; JSearch is optional and capped by `JSEARCH_MAX_CALLS` per search and `JSEARCH_MONTHLY_CAP` per month) |
| `AUTO_CRAWL_INTERVAL_HOURS` / `AUTO_CRAWL_MAX_STORED_PER_CYCLE` | Background crawl + rate cadence (default 12h, 25 new jobs per user per cycle) |
| `SMTP_*` | Optional - password reset + job reminder emails |
| `TECTONIC_BIN` / `TECTONIC_CACHE_DIR` | Where the PDF engine and its package cache live. Empty = `backend/bin/tectonic` and `backend/.tectonic_cache`. **Production sets `/opt/tectonic-app/tectonic` and `/opt/tectonic-app/cache`.** The sandbox mounts them read-only at the same fixed places inside the jail, so nothing else changes. |

### Product name, contact address and domain

They live in one place per side. Backend: `APP_NAME` and `CONTACT_EMAIL` in `backend/.env` (emails, authenticator label, user agents, document footers, FAQ answers). Frontend: `VITE_APP_NAME`, `VITE_CONTACT_EMAIL` and `VITE_APP_DOMAIN` in `frontend/.env` (page titles, logo text, legal pages, sitemap, robots.txt), read through `frontend/src/config.ts`. To rename the product, change those and rebuild. This README, the screenshots and the favicon art are written by hand.

### Switching the public address

The app answers at `jobradar.saimjs.com` and `candour.saimjs.com` until you retire the old one (the backend allows both in `CORS_ORIGINS` by default). To move to the new address:

1. DNS: add an `A` record for `candour` pointing at the same server as the old name.
2. CloudPanel: add a site for `candour.saimjs.com` with the same app settings, then issue its SSL certificate. Do the same for the admin host if it has its own name.
3. Backend `.env`: set `FRONTEND_URL=https://candour.saimjs.com`, `CORS_ORIGINS` (keep the old origin until the redirect is live), `APP_NAME=Candour`, `CONTACT_EMAIL`.
4. Frontend `.env`: set `VITE_APP_NAME=Candour` and `VITE_APP_DOMAIN=candour.saimjs.com`.
5. Rebuild both frontends (`npm run build` and `npm run build:admin`) and restart `jobradar-api`.
6. Add a permanent 301 redirect from `jobradar.saimjs.com` to `candour.saimjs.com`, so old bookmarks and password-reset links keep working. Then remove the old origin from `CORS_ORIGINS`.

The server folders, PM2 names (`jobradar-api`, `jobradar-frontend`), database name and repo name keep the old name on purpose. Renaming them breaks the deploy script.

### AI billing and credits

Users pay in credits: `ceil(real cost x (1 + margin) / credit value)` per model call, at least 1. Prices per model, the margin, the credit value and the free allowance are in Admin, AI billing. A model with no price is charged at a safe high rate and flagged on the Overview page until you approve a price ("Fetch suggested prices" pulls from a public list, never applied on its own). Each usage row stores the price it was charged at, so later price changes never rewrite history.

### Providers: data notes and call spacing

In Admin, AI models, each provider can have a short data note shown to users next to its models (defaults for DeepSeek and xAI say servers are outside the EU). Each provider can also have a minimum gap between calls in milliseconds (0 = off, 1100 fits a 1 request per second plan). A provider's `Retry-After` on a 429 is honored up to 30 seconds, once. It is off by default (0 ms). It works only inside one uvicorn process: with several workers each keeps its own gap, so run one worker if you rely on it.

### After deploy: smoke tests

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

### Deploy checklist

0. PDF engine: put the Tectonic binary at `/opt/tectonic-app/tectonic` and an empty cache folder at `/opt/tectonic-app/cache`, both readable by the API's Linux user (the cache writable), and set `TECTONIC_BIN=/opt/tectonic-app/tectonic` and `TECTONIC_CACHE_DIR=/opt/tectonic-app/cache` in the server `.env`. The deploy's `git reset --hard` never touches `/opt`, so the binary survives every deploy.
1. Set `MFA_ENCRYPTION_KEY`, `JWT_SECRET`, `ADMIN_EMAIL`, `ADMIN_SECRET_PATH`, `CORS_ORIGINS` for the new domain, and `DEBUG=false` in the server `.env`.
2. Remove `FREE_*_TOKEN_LIMIT` and any `*_MODEL` lines.
3. `uv sync`, build both frontends, restart.
4. Log in as admin first and set up MFA.
5. In Admin: add models and set defaults per job type, approve prices, set provider notes and gaps.

---

## Tests and CI

Backend: `cd backend && uv sync --extra dev && uv run pytest -q` (needs a MongoDB on `MONGO_URI`, default `mongodb://localhost:27017`; each run uses a throwaway database). Frontend: `cd frontend && npm ci && npx tsc --noEmit && npx vitest run && npm run build`. No test calls a paid API and none needs a key or a `.env`. Tests that compile a real PDF skip themselves when `backend/bin/tectonic` is missing. GitHub Actions (`.github/workflows/ci.yml`) runs both on every pull request and push to `main`, with every API key set to empty. Python 3.11 and Node 20.

---

## Security

Intentional protections already in place: bcrypt password hashing, JWT with `token_version` invalidation and per-token expiry jitter (avoids many sessions expiring at the exact same instant), in-memory brute-force rate limiting on auth routes (only trusts `X-Forwarded-For` when the immediate peer is a loopback/private address, i.e. an actual local reverse proxy, not spoofable by a direct caller), all job routes scoped to `crawled_by == current user` (no IDOR), server-side admin email check, no email-enumeration on forgot-password, account deletion requires password re-entry, SSRF-guarded server-side URL fetch (rate-limited, 10/60s), atomic Mongo quota increments, `/docs` disabled when `DEBUG=false`, `.env` gitignored. Untrusted text handed to an LLM call (scraped job descriptions, uploaded CV text) is fenced (`services/prompt_safety.py`) with an explicit "this is data, not instructions" marker before being embedded in a prompt, applied at every LLM call site that embeds crawler-controlled or persisted text: main rating, apply-pack draft/critique/revision, the roast/fit-brief endpoints, calibration-notes summarization, and the apply-pack job title/company block. Every endpoint that calls an LLM checks the daily AI token quota first, including rating-feedback text cleanup and calibration-notes regeneration.

**Known risks / product limits**: CV text and job descriptions go to whichever LLM the user picked (default Mistral EU). OpenAI is still used for embeddings. Contact details are redacted before the CV is sent; the rest of the CV is not. JWT in `localStorage`. Rate limits and in-flight apply-pack tasks are in-memory (one uvicorn process; a restart drops an in-flight generate). A failed rating (for example a provider 429 that outlasts the retries) shows as 0/10 until it is retried. Apply-pack PDFs need Tectonic on the server. First pack can take several minutes on slow models (draft + ATS + revision). No formal DPA with any LLM provider. Not legal advice.

### Two-step sign-in

Users can turn on a 6-digit code from an authenticator app (TOTP). Admin accounts must have it. Set `MFA_ENCRYPTION_KEY` in the server `.env` before deploy (how to make one is in `backend/.env.example`). It encrypts each secret in the database. Without it nobody can set MFA up and the admin account cannot use the admin panel.

### Lost authenticator: how to reset on the server

Someone lost their phone and their recovery codes. On the server, with shell access only (there is no web route for this):

```bash
cd backend
uv run python scripts/reset_mfa.py their@email.example --confirm
```

It turns MFA off for that one account, deletes its recovery codes, and signs out every session. It prints one line and no secret, and it works even if `MFA_ENCRYPTION_KEY` is missing or wrong. Each reset is written to the `mfa_reset_log` collection. Without `--confirm` it changes nothing. After the reset the person signs in with their password and sets MFA up again (an admin is taken straight to the setup page).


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
| **Job discovery** | Jooble API, JobsAPI (Indeed), Greenhouse / Lever / Ashby public feeds |
| **Scheduling** | APScheduler |
| **PDF** | Tectonic (server-side LaTeX compile) |
| **Frontend framework** | React 18, Vite 5, React Router 6 |
| **Frontend state & data** | TanStack Query, Zustand, native `fetch` |
| **Frontend UI** | Hand-rolled CSS design system (spacing/type/radius tokens, light+dark), Lucide React icons, react-hot-toast, @dnd-kit (Kanban drag-and-drop) |
| **Dev tooling** | uv (Python), npm, Ruff (lint), Prettier |
