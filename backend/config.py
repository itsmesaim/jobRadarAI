"""
Central configuration. Everything reads from environment variables
(loaded from .env). This is also where the LLM provider switch lives
for later phases - change LLM_PROVIDER and nothing else breaks.
"""

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_BACKEND_DIR = Path(__file__).resolve().parent
_ENV_FILE = _BACKEND_DIR / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(_ENV_FILE), extra="ignore")

    #  App
    # One place for the product identity. Frontend reads VITE_APP_NAME / VITE_CONTACT_EMAIL / VITE_APP_DOMAIN.
    app_name: str = "Candour"
    contact_email: str = (
        ""  # public contact; Reply-To on mail when SMTP_REPLY_TO is blank
    )
    debug: bool = False
    # LaTeX compile safety. "require" = tectonic runs in a bubblewrap jail that can read only
    # its own temp folder (fails closed if bwrap is missing); "off" only for dev machines.
    latex_sandbox: str = "require"
    # Where the Tectonic binary and its package cache live. Empty = backend/bin/tectonic and
    # backend/.tectonic_cache. Production sets /opt/tectonic-app/tectonic and /opt/tectonic-app/cache.
    tectonic_bin: str = ""
    tectonic_cache_dir: str = ""
    latex_max_concurrent: int = 3
    latex_queue_wait_s: int = 25

    #  MongoDB
    # Option A (dev): MONGO_URI=mongodb://localhost:27017
    # Option B (VPS with auth): set MONGO_USER, MONGO_PASSWORD, MONGO_HOST - URI is built automatically
    mongo_uri: str = "mongodb://localhost:27017"
    mongo_db: str = "jobradar"
    mongo_host: str = "localhost"
    mongo_user: str = ""
    mongo_password: str = ""

    # JWT Auth
    # Key that encrypts TOTP secrets at rest. Set it in the server .env before MFA is used. See .env.example.
    mfa_encryption_key: str = ""
    jwt_secret: str = "change-me-in-production"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60 * 24 * 7  # 7 days
    password_reset_expire_minutes: int = 60  # reset link validity
    frontend_url: str = "http://localhost:5173"
    # Admin site address for links in admin mail. Empty: frontend_url/<admin path>.
    admin_url: str = ""

    # Optional SMTP - required to email reset links in production
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from_email: str = ""
    smtp_from_name: str = ""  # blank = app_name
    smtp_reply_to: str = ""  # optional; e.g. support@saimjs.com
    smtp_use_tls: bool = True

    #  CORS (frontend origins)
    cors_origins: list[str] = [
        "http://localhost:5173",  # Vite dev
        "http://127.0.0.1:5173",
        "http://localhost:5174",  # Vite when 5173 is already taken
        "http://127.0.0.1:5174",
        "http://localhost:5175",  # admin app dev
        "http://127.0.0.1:5175",
        # "http://localhost:3000",  # CRA / Next dev
        # Both addresses work until the server is switched (see guides/deployment.md, Switching the public address).
        "https://jobradar.saimjs.com",
        "https://candourai.saimjs.com",
        "https://admin.candourai.saimjs.com",
    ]

    #  LLM
    # Swap provider here only. LangChain abstraction handles the rest.
    # Supported: ollama | xai (Grok) | anthropic | mistral | openai | deepseek
    # Set models in .env: OLLAMA_MODEL, GROK_MODEL / XAI_MODEL, ANTHROPIC_MODEL, ...
    llm_provider: str = "ollama"

    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = ""

    openai_api_key: str = ""
    openai_model: str = ""
    openai_base_url: str = (
        ""  # Optional: set to "https://api.x.ai/v1" to use Grok via OpenAI-compatible
    )

    # xAI / Grok support - accepts common names from .env
    xai_api_key: str = Field(default="", validation_alias="XAI_API_KEY")
    grok_api_key: str = Field(default="", validation_alias="GROK_API_KEY")
    xai_model: str = Field(default="", validation_alias="XAI_MODEL")
    grok_model: str = Field(default="", validation_alias="GROK_MODEL")

    # Mistral - OpenAI-API-compatible endpoint, no extra dependency needed
    # (see services/llm.py). EU-based (GDPR-friendly), free tier available.
    mistral_api_key: str = ""
    mistral_model: str = ""

    # DeepSeek - OpenAI-API-compatible endpoint, same shape as Mistral above.
    deepseek_api_key: str = ""
    deepseek_model: str = "deepseek-chat"
    # Another OpenAI-compatible host serving DeepSeek models, e.g. an EU gateway.
    deepseek_base_url: str = "https://api.deepseek.com"

    # Anthropic Claude
    anthropic_api_key: str = ""
    anthropic_model: str = ""

    # Optional separate model just for job rating (bulk / rate-all).
    # Lets you mix providers, e.g. parse CV with OpenAI, rate jobs with fast Grok.
    # Control everything via .env (RATING_MODEL, RATING_PROVIDER, etc.)
    rating_model: str = ""
    rating_provider: str = (
        ""  # ollama | xai | anthropic | mistral | openai | deepseek (empty = llm_provider)
    )
    # Max concurrent LLM calls during bulk rating. Every call now uses the
    # full-length prompt (see rating.py), so this directly controls tokens/min
    # sent to your rating provider - lower it if you hit 429 TPM rate limits
    # on a low-tier model/org (e.g. gpt-4.1-nano).
    rating_concurrency: int = 4

    # Chat fact check of the free-text reply is skipped when the model that would judge it has one of
    # these words in its name: small models flag correct claims (measured: gpt-5.4-nano warned on 95%
    # of replies). The check of form answers[] always runs. Comma separated, case insensitive.
    reply_check_skip_models: str = "nano,mini"

    langsmith_tracing: bool = False
    langsmith_endpoint: str = ""
    langsmith_api_key: str = ""
    langsmith_project: str = "My first app"
    # true = traces also carry prompts and answers, which hold CV text. Made-up data only.
    langsmith_send_content: bool = False

    # Jooble as a job source. Off: no calls, no auto-scoring of its old jobs, not in digests.
    # JOOBLE_ENABLED=true switches it back on (put Jooble back in the Privacy and Terms pages).
    jooble_enabled: bool = False
    jooble_api_key: str = ""
    # JSearch through OpenWeb Ninja. Missing key: JSearch is skipped, everything else runs.
    openwebninja_api_key: str = ""
    # Free plan: 200 requests a month, hard limit. These are defaults; admin edits override them.
    jsearch_monthly_cap: int = 200
    # Free + paid requests together. Paid stops here even when "allow paid" is on.
    jsearch_monthly_total_cap: int = 1000
    jsearch_allow_paid: bool = (
        False  # pay as you go, off until the admin switches it on
    )
    jsearch_price_per_request: float = 0.005
    # Extra roles and manual searches per user per day (a main-role search is never skipped).
    jsearch_daily_limit: int = 10
    jsearch_warn_at: float = 0.8  # tell the admin at this share of the free requests
    # Jooble is metered too: a hard stop per calendar month.
    jooble_monthly_cap: int = 60
    # Each run searches the primary role in every active location. Other roles and skills
    # get this many more real calls per source (Jooble, Indeed, JSearch); cache hits are free.
    extra_calls_per_source: int = 4
    # Built-in company boards (data/global_boards.json), shared by every user.
    global_boards_enabled: bool = True
    ats_board_concurrency: int = 6  # boards fetched at once
    # Per user, per search: the list cannot flood one account or raise rating costs.
    ats_max_stored_per_run: int = 40
    # Per built-in board, so one big company cannot take the whole cap.
    global_board_max_per_run: int = 5
    # Skip crawled jobs older than this many days.
    max_job_age_days: int = 14

    # Auto scheduler (search + rate every N hours in background)
    auto_crawl_interval_hours: int = 12
    # Cap new jobs stored per user per auto-crawl cycle (does not consume manual search quota)
    auto_crawl_max_stored_per_cycle: int = 25

    # High-score job apply reminders (SMTP required in production)
    job_reminder_enabled: bool = True
    job_reminder_min_score: int = 8
    job_reminder_min_jobs: int = 2  # same threshold as dashboard banner
    job_reminder_max_per_day: int = 3
    job_reminder_email_job_limit: int = 8  # max jobs listed in one email
    # Comma-separated hours, evaluated in each user's own timezone (see
    # User.timezone), e.g. "9,14,19" → 09:00, 14:00, 19:00 local daily
    job_reminder_hours_utc: str = "9,14,19"

    # A job sitting in Applied/Half-applied/Saved for this many days with no
    # status change gets flagged as needing a follow-up nudge.
    stale_followup_days: int = 7

    # Admin / Freemium
    # IMPORTANT: Put real values in .env only. These defaults are safe for git.
    # Do NOT commit your real admin email or secret path.
    admin_email: str = ""
    admin_secret_path: str = (
        ""  # e.g. "k9x7p2mQvL4r" - random string used as URL prefix for admin routes
    )

    # Free tier defaults (per day, reset daily)
    free_search_limit: int = 3
    free_rating_limit: int = 10  # number of jobs that can be rated per period
    free_cv_upload_limit: int = 3  # CV parses cost an LLM call each time
    # Apply pack (ATS keywords + XYZ bullets + LaTeX). 0 = premium only; 1 = one free/day.
    free_apply_pack_limit: int = 1
    # Job chat messages that reach the AI, per user per day. Free local/FAQ replies
    # do not count, and a failed AI call is refunded.
    free_chat_message_limit: int = 40
    # Credits mode: one AI allowance pays for everything (scores, chat, CVs,
    # CV reads). The per-feature counters above are ignored; only the token caps
    # below and the search limit apply. 1 credit = credit_tokens tokens.
    credits_only: bool = True
    credit_tokens: int = (
        1000  # quota units per credit (the caps and top-ups are counted in these)
    )
    # Real-cost credits (services/ai_credits.py). Margin and credit value are editable in Admin;
    # these are only the starting values.
    credit_margin_pct: float = 30.0
    credit_value_usd: float = 0.0005
    # A model with no price is charged at this small rate (USD per 1M tokens), never as free.
    # Admin cannot enable an unpriced model, so this only covers a row removed later or a
    # model chosen from .env; it must not burn a free user's allowance (the old 5/30 rate
    # charged about 86k tokens for one rating). A warning names the model each time it applies.
    unpriced_input_per_m: float = 0.25
    unpriced_output_per_m: float = 1.5
    # One apply pack never charges more than this many times its estimate; the rest is absorbed and logged.
    credit_cap_multiple: int = 2
    # A tailored CV and cover letter runs several model calls. Refuse to start one
    # that cannot finish on what is left, instead of dying half way.
    apply_pack_min_tokens: int = 60_000
    # Measured: one tailored CV and cover letter used about 16k tokens (4 model calls).
    apply_pack_typical_tokens: int = 16_000
    # Most revise passes (each followed by an ATS re-check) for one pack. The loop also
    # stops early when the critic is satisfied, a round does not help, or credits run low.
    apply_pack_max_revise_rounds: int = 3
    # After a search, only this many new jobs are scored on their own (best embedding match first).
    # The rest wait for the user's "Score the rest" button.
    auto_score_top_n: int = 6
    # Free allowance per new user (0 = unlimited), in quota units (1 credit = credit_tokens). These are
    # code defaults only: the Admin panel owns the real values, and .env can no longer change them
    # (the alias below is one nothing sets). See services/ai_credits.get_free_tier.
    free_daily_token_limit: int = Field(
        100_000, validation_alias="code_default_free_daily"
    )  # 100 credits a day
    free_monthly_token_limit: int = Field(
        1_000_000, validation_alias="code_default_free_monthly"
    )  # 1000 a month

    # AI usage tracking - optional; set rates in .env to enable cost estimates in admin
    ai_monthly_budget_usd: float = 0
    ai_cost_per_1k_prompt_tokens: float = 0
    ai_cost_per_1k_completion_tokens: float = 0
    ai_cost_per_1k_embedding_tokens: float = 0


settings = Settings()


def env_free_tier_override_present() -> bool:
    """True if a server .env or environment still sets the old FREE_*_TOKEN_LIMIT lines (now ignored)."""
    import os

    from dotenv import dotenv_values

    names = ("FREE_DAILY_TOKEN_LIMIT", "FREE_MONTHLY_TOKEN_LIMIT")
    if any(n in os.environ for n in names):
        return True
    try:
        file_values = dotenv_values(_ENV_FILE)
    except Exception:
        return False
    return any(n in file_values for n in names)
