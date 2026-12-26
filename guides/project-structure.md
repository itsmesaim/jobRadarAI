# Project structure and API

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
│       │   ├── Settings.tsx           # New Settings page: section nav, ready chip
│       │   ├── settings/              # EditableRow, leave guard, sections/ (one file per section), widgets
│       │   ├── Welcome.tsx / welcome/ # First-time setup wizard (/welcome)
│       │   ├── Admin.tsx
│       │   └── Privacy.tsx / Terms.tsx / Cookies.tsx
│       ├── components/
│       │   ├── JobCard.tsx / JobDetailModal.tsx / ScoreBadge.tsx / StarRating.tsx
│       │   ├── RejectReasonModal.tsx / RadarSweep.tsx / FaqRichText.tsx / FlowDiagram.tsx / Reveal.tsx
│       │   ├── NotificationBell.tsx / CvHistoryBell.tsx / InstallApp.tsx
│       │   ├── NotFound.tsx / ErrorBoundary.tsx
│       │   ├── SetRatingModelModal.tsx / RatingProviderConfirmModal.tsx / RequestModelModal.tsx
│       │   ├── ManualJDModal.tsx / WelcomeModal.tsx / LimitContactModal.tsx / Modal.tsx (Overlay)
│       │   ├── ProgressBar.tsx / StatTile.tsx      # shared dashboard/admin primitives
│       │   └── Navbar.tsx (top bar + mobile bottom tabs) / AuthPageShell.tsx / LegalShell.tsx / ThemeToggle.tsx / Logo.tsx
│       ├── hooks/                     # useIsMobile, useStores (Zustand auth)
│       ├── utils/                     # profileCompleteness (Ready rule: Search gating, wizard, Settings chip), jobLabels, theme, time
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
| POST | `/users/notes/tidy` | AI rewrite of the user's notes, to preview; saves nothing |
| POST | `/users/ats-boards/check` | Check a company career link before adding it |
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
