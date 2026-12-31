"""
Daily email reminders for high-scoring unapplied jobs.

Sends up to N emails per user per day (default 2) when they have enough
NEW jobs scoring at or above the configured threshold (default 8/10).
"""

import asyncio
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from bson import ObjectId

from config import settings
from database import get_database
from services.jd_text import no_short_previews
from services.digest_email import slot_for_hour
from services.email import (
    send_apply_reminder_email,
    smtp_configured,
    smtp_missing_reason,
)
from services.job_filters import not_level_hidden, not_level_hidden_for
from services.job_age import is_open, job_age_days, open_fields, open_job_query
from services.limits import _reset_if_new_day

DEFAULT_TIMEZONE = "UTC"
SWEEP_WINDOW_MINUTES = 15


def _parse_reminder_hours() -> list[int]:
    raw = (settings.job_reminder_hours_utc or "9,14,19").strip()
    hours: list[int] = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            hour = int(part)
        except ValueError:
            continue
        if 0 <= hour <= 23:
            hours.append(hour)
    return hours or [9, 14, 19]


def _is_users_reminder_slot(user: dict, now_utc: datetime) -> bool:
    """True if it's currently one of the reminder hours in the user's own timezone."""
    tz_name = user.get("timezone") or DEFAULT_TIMEZONE
    try:
        local = now_utc.astimezone(ZoneInfo(tz_name))
    except Exception:
        local = now_utc.astimezone(ZoneInfo(DEFAULT_TIMEZONE))
    hours = user.get("reminder_hours") or _parse_reminder_hours()
    return local.hour in hours and local.minute < SWEEP_WINDOW_MINUTES


def _high_score_unapplied_filter(
    user_id: str, level_ok: dict, *, min_score: int
) -> dict:
    rating_key = f"ratings.{user_id}.score"
    status_key = f"status_{user_id}"
    hidden_key = f"hidden_{user_id}"
    open_q = open_job_query(user_id)
    return {
        "crawled_by": user_id,
        hidden_key: {"$ne": True},
        rating_key: {"$gte": min_score},
        f"closed_{user_id}_at": open_q[f"closed_{user_id}_at"],
        "$and": [
            {"$or": [{status_key: {"$exists": False}}, {status_key: "NEW"}]},
            {"$or": open_q["$or"]},
            no_short_previews(),
            level_ok,  # never push a job the user's level hides
        ],
    }


async def count_high_score_unapplied_jobs(user_id: str, *, min_score: int) -> int:
    db = get_database()
    # ponytail: stale-by-text can't be a Mongo filter, so count in Python; fine
    # for the few hundred 8+ jobs a user has.
    docs = await db.jobs.find(
        _high_score_unapplied_filter(
            user_id, await not_level_hidden_for(db, user_id), min_score=min_score
        ),
        open_fields(user_id),
    ).to_list(length=None)
    return sum(1 for d in docs if is_open(d, user_id))


async def get_high_score_unapplied_jobs(
    user_id: str,
    *,
    min_score: int,
    limit: int = 8,
) -> list[dict]:
    """NEW/unapplied jobs rated >= min_score that were never in a digest,
    highest score first, newest first on a tie."""
    db = get_database()
    rating_key = f"ratings.{user_id}.score"

    jobs = (
        await db.jobs.find(
            {
                **_high_score_unapplied_filter(
                    user_id,
                    await not_level_hidden_for(db, user_id),
                    min_score=min_score,
                ),
                f"emailed_{user_id}": {"$exists": False},  # never repeat a job
            }
        )
        .sort([(rating_key, -1), ("crawled_at", -1)])
        .to_list(length=None)
    )
    jobs = [j for j in jobs if is_open(j, user_id)][:limit]  # drop stale listings

    results: list[dict] = []
    for job in jobs:
        rating = job.get("ratings", {}).get(user_id, {})
        strengths = rating.get("matched_strengths") or []
        results.append(
            {
                "id": str(job["_id"]),
                "title": job.get("title") or "Untitled role",
                "company": job.get("company") or "",
                "location": job.get("location") or "",
                "score": rating.get("score"),
                "url": job.get("url") or "",
                "verdict": rating.get("verdict") or "",
                "top_strength": strengths[0] if strengths else "",
                "posted_days": job_age_days(job),
            }
        )
    return results


async def _digest_stats(user: dict, *, min_score: int) -> dict:
    """Display-only numbers for the digest header; does not affect selection."""
    db = get_database()
    user_id = str(user["_id"])
    now = datetime.now(timezone.utc)
    new_today = await db.jobs.count_documents(
        {
            **_high_score_unapplied_filter(
                user_id, not_level_hidden(user), min_score=min_score
            ),
            "crawled_at": {"$gte": now - timedelta(days=1)},
        }
    )
    applied_this_week = await db.jobs.count_documents(
        {
            "crawled_by": user_id,
            f"status_{user_id}": "APPLIED",
            f"status_at_{user_id}": {"$gte": now - timedelta(days=7)},
        }
    )
    try:
        local_hour = now.astimezone(
            ZoneInfo(user.get("timezone") or DEFAULT_TIMEZONE)
        ).hour
    except Exception:
        local_hour = now.hour
    return {
        "new_today": new_today,
        "applied_this_week": applied_this_week,
        "slot": slot_for_hour(local_hour),
    }


async def _reminders_sent_today(user: dict) -> int:
    user = await _reset_if_new_day(user)
    return int(user.get("usage", {}).get("reminder_emails", 0) or 0)


async def _increment_reminder_count(user_id: str) -> None:
    db = get_database()
    await db.users.update_one(
        {"_id": ObjectId(user_id)},
        {"$inc": {"usage.reminder_emails": 1}},
    )


REMINDER_LOCK_MINUTES = 10  # longer than one send; expires if a run crashes


async def _try_send_reminder_for_user(user: dict) -> dict:
    """Send one reminder email if the user qualifies. Returns a small status dict.

    Each process runs its own scheduler (max_instances=1 only guards within
    one process), so overlapping runs from two processes, e.g. during a PM2
    restart, are serialised with an atomic per-user lock in MongoDB.
    """
    user_id = str(user["_id"])
    email = user.get("email", user_id)

    if user.get("email_reminders_enabled", True) is False:
        return {"email": email, "skipped": "disabled"}
    if user.get("suspended"):  # a paused account cannot switch the mail off
        return {"email": email, "skipped": "paused"}

    db = get_database()
    now = datetime.now(timezone.utc)
    locked = await db.users.find_one_and_update(
        {
            "_id": ObjectId(user_id),
            "$or": [
                {"reminder_lock_until": {"$exists": False}},
                {"reminder_lock_until": {"$lt": now}},
            ],
        },
        {
            "$set": {
                "reminder_lock_until": now + timedelta(minutes=REMINDER_LOCK_MINUTES)
            }
        },
        projection={"_id": 1},
    )
    if not locked:
        return {"email": email, "skipped": "in_progress"}
    try:
        return await _send_reminder_locked(user)
    finally:
        await db.users.update_one(
            {"_id": ObjectId(user_id)}, {"$unset": {"reminder_lock_until": ""}}
        )


async def _send_reminder_locked(user: dict) -> dict:
    user_id = str(user["_id"])
    email = user.get("email", user_id)
    name = user.get("name") or "there"

    sent_today = await _reminders_sent_today(user)
    if sent_today >= settings.job_reminder_max_per_day:
        return {"email": email, "skipped": "daily_cap"}

    total_count = await count_high_score_unapplied_jobs(
        user_id,
        min_score=settings.job_reminder_min_score,
    )
    if total_count < settings.job_reminder_min_jobs:
        return {
            "email": email,
            "skipped": "not_enough_jobs",
            "count": total_count,
        }

    jobs = await get_high_score_unapplied_jobs(
        user_id,
        min_score=settings.job_reminder_min_score,
        limit=settings.job_reminder_email_job_limit,
    )
    if not jobs:  # every qualifying job was already in an earlier digest
        return {"email": email, "skipped": "nothing_new", "count": total_count}

    dashboard_url = f"{settings.frontend_url.rstrip('/')}/"

    if not smtp_configured():
        reason = smtp_missing_reason() or "unknown"
        if settings.debug:
            top = ", ".join(f"{j['title']} ({j['score']}/10)" for j in jobs[:5])
            print(
                f"[reminders] [{user_id}] SMTP not configured ({reason}) - "
                f"would email {len(jobs)} high-score jobs: {top}"
            )
        return {"email": email, "skipped": "smtp_not_configured", "count": len(jobs)}

    try:
        from routes.support import unsubscribe_token

        await asyncio.to_thread(
            send_apply_reminder_email,
            unsubscribe_url=(
                f"{settings.frontend_url.rstrip('/')}/api/support/unsubscribe"
                f"?token={unsubscribe_token(user_id, 'unsubscribe_reminders')}"
            ),
            to_email=email,
            user_name=name,
            jobs=jobs,
            total_count=total_count,
            min_score=settings.job_reminder_min_score,
            dashboard_url=dashboard_url,
            **await _digest_stats(user, min_score=settings.job_reminder_min_score),
        )
        await _increment_reminder_count(user_id)
        # Only after a successful send, so a failed mail does not burn the jobs.
        await get_database().jobs.update_many(
            {"_id": {"$in": [ObjectId(j["id"]) for j in jobs]}},
            {"$set": {f"emailed_{user_id}": datetime.now(timezone.utc)}},
        )
        print(
            f"[reminders] [{user_id}] ✓ Sent reminder ({len(jobs)} jobs ≥ "
            f"{settings.job_reminder_min_score}/10)"
        )
        return {"email": email, "sent": True, "count": len(jobs)}
    except Exception as e:
        print(f"[reminders] [{user_id}] ✗ Failed to send: {type(e).__name__}")
        return {"email": email, "error": str(e)}


async def send_job_apply_reminders() -> None:
    """Sweep tick: remind every user whose local time is in a reminder-hour window."""
    if not settings.job_reminder_enabled:
        return

    db = get_database()
    users = await db.users.find({"cv": {"$exists": True}}).to_list(length=None)

    now_utc = datetime.now(timezone.utc)
    due = [u for u in users if _is_users_reminder_slot(u, now_utc)]
    if not due:
        return

    print(
        f"[reminders] === REMINDER RUN ({len(due)}/{len(users)} users due) {now_utc.isoformat()} ==="
    )

    sent = 0
    skipped = 0
    for user in due:
        result = await _try_send_reminder_for_user(user)
        if result.get("sent"):
            sent += 1
        else:
            skipped += 1

    print(f"[reminders] === DONE sent={sent} skipped={skipped} ===")
