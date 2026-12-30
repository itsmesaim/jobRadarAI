"""
Crawler routes.

POST /crawler/search  , manual trigger (capped 3/day)
GET  /crawler/status  , last crawl info for current user
"""

import asyncio
from datetime import datetime, timedelta, timezone

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, status

from config import settings
from database import get_database
from deps import get_current_user
from services import promos, search_cache
from services.job_filters import (
    level_hidden_query,
    not_level_hidden,
    not_level_hidden_for,
)
from services.job_age import SAVED_STATUSES, WAITING_STATUSES, age_prefs
from services.rating import rateable_jobs
from services import source_errors as se
from services.markets import search_locations
from services.ats_boards_crawler import crawl_jobs_for_user_ats_boards
from services.job_age import is_open, open_fields, open_job_query
from services.jooble_crawler import crawl_jobs_for_user_jooble
from services.jsearch_crawler import crawl_jobs_for_user_jsearch
from services.limits import (
    CRAWL_STALE_SECONDS,
    check_and_increment_search,
    claim_task,
    get_user_usage,
    refund_search,
    release_task,
    task_running,
)

router = APIRouter(prefix="/crawler", tags=["crawler"])


async def get_apply_soon_count(db, user_id: str, since: datetime | None = None) -> int:
    """Jobs scoring 8+/10, still New, surfaced on the Dashboard reminder
    banner and the notification bell (routes/users.py). With `since`, only
    counts jobs rated after that time, used to tell "newly qualified" apart
    from "still qualifies from before" for the bell's unseen badge."""
    hidden_key = f"hidden_{user_id}"
    rating_key = f"ratings.{user_id}.score"
    status_key = f"status_{user_id}"
    open_q = open_job_query(user_id)
    query = {
        "crawled_by": user_id,
        hidden_key: {"$ne": True},
        rating_key: {"$gte": 8},
        f"closed_{user_id}_at": open_q[f"closed_{user_id}_at"],
        "$and": [
            {"$or": [{status_key: {"$exists": False}}, {status_key: "NEW"}]},
            {"$or": open_q["$or"]},
            await not_level_hidden_for(db, user_id),
        ],
    }
    if since:
        query[f"ratings.{user_id}.rated_at"] = {"$gt": since}
    # Closed / past-closing / stale jobs are not "apply soon".
    docs = await db.jobs.find(query, open_fields(user_id)).to_list(length=None)
    return sum(1 for d in docs if is_open(d, user_id))


def _stale_followup_query(user_id: str, prefs: dict, now: datetime) -> dict:
    """Waiting on a reply (applied, interviewing, follow up) after prefs["followup"] days,
    saved / half applied after prefs["saved"] days, counted from the last status change
    (date added for status changes that predate status_at)."""
    status_key = f"status_{user_id}"
    status_at_key = f"status_at_{user_id}"

    def group(statuses, days):
        cutoff = now - timedelta(days=days)
        return {
            status_key: {"$in": list(statuses)},
            "$or": [
                {status_at_key: {"$lte": cutoff}},
                {status_at_key: {"$exists": False}, "crawled_at": {"$lte": cutoff}},
            ],
        }

    return {
        "crawled_by": user_id,
        f"hidden_{user_id}": {"$ne": True},
        "$or": [
            group(WAITING_STATUSES, prefs["followup"]),
            group(SAVED_STATUSES, prefs["saved"]),
        ],
    }


async def get_stale_followup_count(db, user_id: str, prefs: dict | None = None) -> int:
    """Jobs with no status change for too long, see _stale_followup_query."""
    prefs = prefs or age_prefs(None)
    return await db.jobs.count_documents(
        _stale_followup_query(user_id, prefs, datetime.now(timezone.utc))
    )


async def get_stale_followup_jobs(
    db,
    user_id: str,
    limit: int = 5,
    last_seen: datetime | None = None,
    prefs: dict | None = None,
) -> list[dict]:
    """Same jobs as get_stale_followup_count, but named, title/company/days
    stale, for the notification bell, which needs specifics rather than a
    bare count (a user can't act on "1 job" without knowing which one).
    Each job also gets `newly_stale`: whether it crossed the stale threshold
    after `last_seen`, used by the bell to only badge genuinely new items
    while still listing every currently-stale job."""
    prefs = prefs or age_prefs(None)
    now = datetime.now(timezone.utc)
    status_key = f"status_{user_id}"
    status_at_key = f"status_at_{user_id}"
    cursor = db.jobs.find(
        _stale_followup_query(user_id, prefs, now),
        {"title": 1, "company": 1, status_key: 1, status_at_key: 1, "crawled_at": 1},
    ).limit(limit)
    jobs = []
    async for job in cursor:
        last_update = job.get(status_at_key) or job.get("crawled_at") or now
        if last_update.tzinfo is None:
            last_update = last_update.replace(tzinfo=timezone.utc)
        days_stale = (now - last_update).days
        limit_days = (
            prefs["followup"]
            if job.get(status_key) in WAITING_STATUSES
            else prefs["saved"]
        )
        stale_since = last_update + timedelta(days=limit_days)
        jobs.append(
            {
                "id": str(job["_id"]),
                "title": job.get("title", "Untitled"),
                "company": job.get("company", ""),
                "status": job.get(status_key, "SAVED"),
                "days_stale": days_stale,
                "newly_stale": last_seen is None or stale_since > last_seen,
            }
        )
    return jobs


@router.post("/search")
async def manual_search(user=Depends(get_current_user)):
    db = get_database()
    user_id = str(user["_id"])

    # One search at a time per user. Claimed before the quota is touched, so a
    # refresh + click again neither runs twice nor costs a second search.
    if not await claim_task(user_id, "crawl", CRAWL_STALE_SECONDS):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A search is already running. Wait for it to finish, then check your jobs.",
        )
    charged = False
    try:
        # Cards exist but all are off: say so before anything is charged.
        # Every board, the user's own too, is filtered by the enabled countries.
        if user.get("markets") and not search_locations(user):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Switch on at least one country in Settings, then search.",
            )

        # Freemium check
        allowed, message, remaining = await check_and_increment_search(user)
        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=message,
            )
        charged = True
        started = datetime.now(timezone.utc)

        # Jooble + JSearch + company boards (Greenhouse/Lever/Ashby).
        result_jooble, result_ats, result_js = await asyncio.gather(
            crawl_jobs_for_user_jooble(user, cache_max_age=search_cache.MANUAL_MAX_AGE),
            crawl_jobs_for_user_ats_boards(
                user, cache_max_age=search_cache.MANUAL_MAX_AGE
            ),
            crawl_jobs_for_user_jsearch(user, trigger="manual"),
        )
        summary = se.summarize(
            jooble=result_jooble,
            ats=result_ats,
            jsearch=result_js if settings.openwebninja_api_key else None,
        )
        stored_now = (
            result_jooble["stored"] + result_ats["stored"] + result_js["stored"]
        )
        await se.record_crawl_status(
            user_id, summary["all_errors"], stored_now, summary["partial"]
        )
        await se.alert_admin(summary["all_errors"])
        if summary["all_failed"]:
            await refund_search(user_id)
            charged = False
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=summary["message"],
            )
    except HTTPException:
        raise
    except Exception:
        if charged:
            await refund_search(user_id)
        raise
    finally:
        await release_task(user_id, "crawl")

    result = {
        "found": result_jooble["found"] + result_ats["found"] + result_js["found"],
        "stored": stored_now,
        "skipped": result_jooble["skipped"]
        + result_ats["skipped"]
        + result_js["skipped"],
        "ats_boards": result_ats.get("boards", 0),
        # New jobs that were already old on arrival: stored, shown under Old jobs.
        "new_old": result_ats.get("new_old", 0) + result_js.get("new_old", 0),
    }
    hidden = level_hidden_query(user)
    new_hidden = 0
    if hidden and stored_now:
        new_hidden = await db.jobs.count_documents(
            {"crawled_by": user_id, "crawled_at": {"$gte": started}, "$and": [hidden]}
        )

    await db.users.update_one(
        {"_id": ObjectId(user_id)},
        {"$set": {"last_crawl_at": datetime.now(timezone.utc)}},
    )

    usage = await get_user_usage(user_id)
    return {
        "message": "Crawl complete.",
        "warning": summary["message"],
        "source_errors": summary["errors"],
        "found": result["found"],
        "stored": result["stored"],
        "skipped": result["skipped"],
        "new_old": result["new_old"],
        "new_hidden": new_hidden,
        "ats_boards": result.get("ats_boards", 0),
        "searches_remaining": usage.get("search_limit", 0)
        - usage.get("searches_used", 0),
    }


async def _score_rest_credits(user: dict, jobs: int) -> int | None:
    """Estimated credits to score `jobs` more jobs on this user's rating model."""
    if jobs <= 0:
        return 0
    try:
        from services import ai_credits
        from services.ai_models import chosen_model

        provider, model = await chosen_model(user, "rating")
        est = await ai_credits.estimate_credits("rating", provider, model)
        return est["credits"] * jobs if est else None
    except Exception:
        return None


@router.get("/status")
async def crawl_status(user=Depends(get_current_user)):
    db = get_database()
    user_id = str(user["_id"])
    hidden_key = f"hidden_{user_id}"
    rating_key = f"ratings.{user_id}.score"
    status_key = f"status_{user_id}"
    base_filter = {
        "crawled_by": user_id,
        hidden_key: {"$ne": True},
        "$and": [not_level_hidden(user)],
    }

    total_jobs = await db.jobs.count_documents(base_filter)
    apply_soon_count = await get_apply_soon_count(db, user_id)
    active_status = {
        "$or": [
            {status_key: {"$exists": False}},
            {status_key: {"$nin": ["APPLIED", "REJECTED", "OFFER"]}},
        ]
    }
    strong_matches_count = await db.jobs.count_documents(
        {**base_filter, rating_key: {"$gte": 7}, **active_status}
    )
    # The same set "Score the rest" would rate, so the count and the price match it.
    unrated_count = len(
        await rateable_jobs(db, user, projection={"posted_at": 1, "crawled_at": 1})
    )
    active_count = await db.jobs.count_documents({**base_filter, **active_status})

    # Follow-up nudge: jobs sitting in Applied/Half-applied/Saved for too
    # long with no status change. status_at_{user_id} is only set going
    # forward (added when this feature shipped), for older status changes
    # that predate it, fall back to crawled_at as a best-effort proxy so
    # existing pipeline jobs aren't silently excluded forever.
    stale_followup_count = await get_stale_followup_count(db, user_id, age_prefs(user))

    await promos.claim_live(user)  # a running offer shows up without spending first
    usage = await get_user_usage(user_id)
    is_full = (
        usage.get("full_access")
        or usage.get("is_admin")
        or (
            usage.get("full_access_until")
            and datetime.now(timezone.utc)
            < datetime.fromisoformat(
                usage.get("full_access_until").replace("Z", "+00:00")
            )
        )
    )
    token_unlimited = is_full or usage.get("unlimited")
    crawl_doc = (
        await db.users.find_one(
            {"_id": ObjectId(user_id)},
            {"tasks": 1, "crawl_status": 1, "last_auto_score": 1},
        )
        or {}
    )
    last_errors = (crawl_doc.get("crawl_status") or {}).get("errors") or []
    # Only the scoring run that followed the last search counts.
    run = crawl_doc.get("last_auto_score")
    searched = user.get("last_crawl_at")
    scoring = (
        {"scored": run["scored"], "failed": run["failed"]}
        if run and (not searched or run["at"] >= searched)
        else None
    )
    return {
        "last_search_scoring": scoring,
        "jooble_enabled": settings.jooble_enabled,
        "last_crawl_at": user.get("last_crawl_at"),
        "crawl_in_progress": task_running(crawl_doc, "crawl", CRAWL_STALE_SECONDS),
        "last_crawl_errors": se.visible(last_errors),
        "last_crawl_message": se.describe(last_errors),
        "last_crawl_partial": bool(
            (crawl_doc.get("crawl_status") or {}).get("partial")
        ),
        "searches_used": usage.get("searches_used", 0),
        "search_limit": 9999 if is_full else usage.get("search_limit", 0),
        "ratings_used": usage.get("ratings_used", 0),
        "rating_limit": 9999 if is_full else usage.get("rating_limit", 0),
        "apply_packs_used": usage.get("apply_packs_used", 0),
        "apply_pack_limit": 9999 if is_full else usage.get("apply_pack_limit", 0),
        "apply_packs_remaining": (
            9999
            if is_full
            else max(
                0,
                int(usage.get("apply_pack_limit", 0) or 0)
                - int(usage.get("apply_packs_used", 0) or 0),
            )
        ),
        "daily_tokens_used": usage.get("daily_tokens_used", 0),
        "monthly_tokens_used": usage.get("monthly_tokens_used", 0),
        "daily_token_limit": (
            0 if token_unlimited else usage.get("daily_token_limit", 0)
        ),
        "monthly_token_limit": (
            0 if token_unlimited else usage.get("monthly_token_limit", 0)
        ),
        "daily_tokens_remaining": usage.get("daily_tokens_remaining"),
        "monthly_tokens_remaining": usage.get("monthly_tokens_remaining"),
        "token_quota_unlimited": token_unlimited,
        # Recharged credits: the page needs these to know a user with an empty daily
        # allowance can still spend. Without them the UI showed "used up" after a top-up.
        "topup_credits_remaining": usage.get("topup_credits_remaining", 0),
        "topup_expires_at": usage.get("topup_expires_at"),
        "promo_credits_remaining": usage.get("promo_credits_remaining", 0),
        "promo_expires_at": usage.get("promo_expires_at"),
        "free_packs": usage.get("free_packs", 0),
        "plan_name": usage.get("plan_name"),
        "plan_until": usage.get("plan_until"),
        "full_access": is_full,
        "full_access_until": usage.get("full_access_until"),
        "my_jobs": total_jobs,
        "is_admin": usage.get("is_admin", False),
        "apply_soon_count": apply_soon_count,
        "strong_matches_count": strong_matches_count,
        "unrated_count": unrated_count,
        "score_rest_credits": await _score_rest_credits(user, unrated_count),
        "auto_score_top_n": settings.auto_score_top_n,
        "active_count": active_count,
        "stale_followup_count": stale_followup_count,
        "stale_followup_days": age_prefs(user)["followup"],
    }
