# System architecture

## High-Level Overview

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

## Data Model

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

## Sequence: Job Discovery, Rating & Calibration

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
