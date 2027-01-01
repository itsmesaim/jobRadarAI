"""
Candour, application entry point.

Run from inside the backend/ folder:
    uv run uvicorn main:app --reload
"""

import asyncio
import signal
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from pathlib import Path

from dotenv import load_dotenv

_BACKEND_DIR = Path(__file__).resolve().parent
load_dotenv(_BACKEND_DIR / ".env")

from config import settings

from services.tracing import apply_env

apply_env(settings)

from core.security import is_weak_jwt_secret
from database import close_mongo_connection, connect_to_mongo, get_database
from routes import (
    admin,
    announcements,
    auth,
    calibration,
    crawler,
    cv,
    jobs,
    support,
    users,
)
from services.email import gmail_from_mismatch, smtp_configured, smtp_missing_reason
from services.scheduler import start_scheduler, shutdown_scheduler

if not settings.debug and is_weak_jwt_secret(settings.jwt_secret):
    raise RuntimeError(
        "JWT_SECRET is missing, default, or shorter than 48 characters. "
        "Set a strong secret in .env before running with DEBUG=false."
    )


def _stop_builds_on_signal() -> dict:
    """uvicorn waits for open pages before it runs the shutdown part of lifespan, and a page
    waiting for a CV stays open for minutes. So builds stop as soon as the signal comes.
    Returns the handlers to put back."""
    if threading.current_thread() is not threading.main_thread():
        return {}
    loop, running, before = asyncio.get_running_loop(), set(), {}

    def stop() -> None:
        running.add(asyncio.ensure_future(jobs.stop_apply_packs()))

    for sig in (signal.SIGINT, signal.SIGTERM):
        previous = signal.getsignal(sig)
        if not callable(previous):  # nobody would stop the server after us
            continue

        def handler(signum, frame, previous=previous):
            loop.call_soon_threadsafe(stop)
            previous(signum, frame)

        before[sig] = previous
        signal.signal(sig, handler)
    return before


@asynccontextmanager
async def lifespan(app: FastAPI):
    # ── startup ──
    await connect_to_mongo()
    db = get_database()
    # enforce one account per email at the DB level
    await db.users.create_index("email", unique=True)

    from services.ai_models import (
        backfill_admin_assigned,
        seed_default_rating_models,
    )

    try:
        # Old index predates the "purpose" field (rating vs cv_parsing),
        # drop it so the same provider/model can exist once per purpose.
        await db.rating_models.drop_index("provider_1_model_1")
    except Exception:
        pass
    await db.rating_models.create_index(
        [("provider", 1), ("model", 1), ("purpose", 1)], unique=True
    )
    await seed_default_rating_models(db)
    try:
        marked = await backfill_admin_assigned(db)
        if marked:
            print(f"[startup] Marked {marked} model pick(s) as Admin assigned")
    except Exception as exc:
        print(f"[startup] WARNING: model assignment backfill failed: {exc}")

    from services.ai_billing import migrate_low_line_to_two

    try:
        await migrate_low_line_to_two()
    except Exception as exc:
        print(f"[startup] WARNING: low-balance line migration failed: {exc}")

    from services.cv_parser import backfill_project_tech, repair_saved_cvs

    try:
        await backfill_project_tech(db)
    except Exception as exc:
        print(f"[startup] WARNING: project technologies backfill failed: {exc}")

    try:
        await repair_saved_cvs(db)
    except Exception as exc:
        print(f"[startup] WARNING: repair of saved CVs failed: {exc}")

    cut_off = await jobs.clear_cut_off_packs(db)
    if cut_off:
        print(f"[startup] Cleared {cut_off} CV build(s) cut off by a restart")

    from services.rating import clear_cut_off_ratings

    cut_off = await clear_cut_off_ratings(db)
    if cut_off:
        print(
            f"[startup] Freed {cut_off} job(s) whose scoring was cut off by a restart"
        )

    orphan_result = await db.jobs.delete_many(
        {
            "$or": [
                {"crawled_by": {"$exists": False}},
                {"crawled_by": None},
                {"crawled_by": ""},
            ]
        }
    )
    if orphan_result.deleted_count:
        print(
            f"[startup] Removed {orphan_result.deleted_count} orphan job(s) "
            "without a user owner"
        )

    # Drop older duplicate rows (same user + url_hash) so the unique index can be built
    dup_groups = await db.jobs.aggregate(
        [
            {"$match": {"crawled_by": {"$exists": True, "$ne": ""}}},
            {
                "$group": {
                    "_id": {"user": "$crawled_by", "url_hash": "$url_hash"},
                    "ids": {"$push": "$_id"},
                    "count": {"$sum": 1},
                }
            },
            {"$match": {"count": {"$gt": 1}}},
        ]
    ).to_list(length=None)
    dup_removed = 0
    for group in dup_groups:
        ids = group["ids"]
        keep = max(ids)
        to_delete = [oid for oid in ids if oid != keep]
        if to_delete:
            result = await db.jobs.delete_many({"_id": {"$in": to_delete}})
            dup_removed += result.deleted_count
    if dup_removed:
        print(f"[startup] Removed {dup_removed} duplicate job(s) per user/url")

    # Per-user job isolation + dedup (never share listings across accounts). After the
    # clean-up above: the unique index cannot be built while copies exist.
    try:
        await db.jobs.create_index(
            [("crawled_by", 1), ("url_hash", 1)],
            unique=True,
            name="uniq_user_url_hash",
        )
        await db.jobs.create_index(
            [("crawled_by", 1), ("content_fingerprint", 1)],
            name="user_content_fingerprint",
        )
        await db.jobs.create_index([("crawled_by", 1), ("text_key", 1)])
        await db.jobs.create_index([("crawled_by", 1), ("crawled_at", -1)])
    except Exception as exc:
        print(f"[startup] WARNING: job index setup failed: {exc}")

    if is_weak_jwt_secret(settings.jwt_secret):
        print(
            "[startup] SECURITY: JWT_SECRET is default, empty, or too short, "
            "set a 48+ character random value in .env before production"
        )
    if settings.debug:
        print(
            "[startup] SECURITY: DEBUG=true, password reset links may print to logs; "
            "set DEBUG=false in production"
        )
    if not admin_secret:
        print(
            "[startup] SECURITY: ADMIN_SECRET_PATH unset, admin API disabled "
            "(set in .env for admin panel)"
        )

    if settings.jooble_enabled and not settings.jooble_api_key:
        print(
            "[startup] WARNING: JOOBLE_API_KEY unset, Jooble crawler will not fetch jobs"
        )

    if smtp_configured():
        print(
            f"[startup] SMTP ready (from {settings.smtp_from_name} "
            f"<{settings.smtp_from_email}>)"
        )
        gmail_warn = gmail_from_mismatch()
        if gmail_warn:
            print(f"[startup] SMTP warning: {gmail_warn}")
    else:
        reason = smtp_missing_reason() or "unknown"
        print(
            f"[startup] SMTP not configured ({reason}), "
            "emails will not send; reset links print when DEBUG=true"
        )

    # Start automatic crawl + rate (every 12 hours)
    start_scheduler()

    # Probe the default AI models in the background: warns in the log and on the Admin
    # page, costs no user anything, never blocks or crashes startup.
    try:
        from services.model_health import start_background_check

        start_background_check()
    except Exception as exc:
        print(f"[startup] WARNING: model probe not started: {exc}")

    handlers = _stop_builds_on_signal()

    yield

    # ── shutdown ──
    await jobs.stop_apply_packs()  # before the database closes
    for sig, previous in handlers.items():
        signal.signal(sig, previous)
    shutdown_scheduler()
    await close_mongo_connection()


app = FastAPI(
    title=settings.app_name,
    lifespan=lifespan,
    docs_url="/docs" if settings.debug else None,
    redoc_url="/redoc" if settings.debug else None,
    openapi_url="/openapi.json" if settings.debug else None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=[
        "Content-Disposition",
        "X-Apply-Pack-Overflow",
        "X-Apply-Pack-Warnings",
        "X-Apply-Pack-Left-Out",
    ],
)

# ── routers ──
app.include_router(auth.router)
app.include_router(cv.router)
app.include_router(crawler.router)
app.include_router(jobs.router)
app.include_router(users.router)
app.include_router(calibration.router)
app.include_router(support.router)
app.include_router(announcements.router)

# Admin routes are mounted under a random secret path for obscurity.
# Example: /<ADMIN_SECRET_PATH>/users
# Only the configured admin email can actually use them.
# The secret MUST come from .env, never hardcode or commit real value.
admin_secret = (getattr(settings, "admin_secret_path", "") or "").strip("/")
if admin_secret:
    app.include_router(admin.router, prefix=f"/{admin_secret}")
else:
    print(
        "[startup] WARNING: ADMIN_SECRET_PATH not set in .env, admin routes disabled for security"
    )


@app.get("/", tags=["health"])
async def root():
    return {"status": "ok", "service": settings.app_name}


@app.get("/health", tags=["health"])
async def health():
    try:
        await get_database().command("ping")
    except Exception:
        raise HTTPException(status_code=503, detail="database unavailable")
    return {"status": "healthy"}
