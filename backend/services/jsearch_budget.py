"""JSearch (OpenWeb Ninja) request budget, request log and usage numbers.

Free plan: 200 requests a month, a hard limit. Paid requests ($0.005 each) are off by default and
stop at `monthly_total_cap` (free + paid) even when switched on. The month is the calendar month
(UNCONFIRMED: OpenWeb Ninja does not say when its quota resets). A failed request counts.

`reserve` is atomic, so searches running in parallel can never overspend. One document per month
in `api_quota` (`_id` "jsearch:2026-12"), one per user and day for the daily limit, and one
`search_requests` row per request, cache hits included at zero cost.
"""

import calendar
from datetime import datetime, timedelta, timezone

from pymongo.errors import DuplicateKeyError

from config import settings
from database import get_database
from services import api_quota, search_plan
from services import source_errors as se

SOURCE = "jsearch"
SETTINGS_ID = "jsearch_settings"
LOCATION_COUNTS = (1, 3, 5)
_logged_index: set[str] = set()


class DailyLimit(Exception):
    """This user's daily limit for extra-role and manual requests is used. Not shown to users."""


async def get_settings() -> dict:
    """Admin-edited values, else the server defaults."""
    doc = await get_database().system_state.find_one({"_id": SETTINGS_ID}) or {}
    return {
        "monthly_free_cap": int(
            doc.get("monthly_free_cap", settings.jsearch_monthly_cap)
        ),
        "monthly_total_cap": int(
            doc.get("monthly_total_cap", settings.jsearch_monthly_total_cap)
        ),
        "per_user_daily_limit": int(
            doc.get("per_user_daily_limit", settings.jsearch_daily_limit)
        ),
        "allow_paid": bool(doc.get("allow_paid", settings.jsearch_allow_paid)),
        "warn_at": float(doc.get("warn_at", settings.jsearch_warn_at)),
    }


async def save_settings(patch: dict) -> dict:
    await get_database().system_state.update_one(
        {"_id": SETTINGS_ID}, {"$set": patch}, upsert=True
    )
    return await get_settings()


def _day_key(user_id: str, now: datetime) -> str:
    return f"{SOURCE}-day:{user_id}:{now:%Y-%m-%d}"


async def _count_day(user_id: str, limit: int, block: bool, now: datetime) -> None:
    """Count one request against the user's day. Only `block` requests can be refused."""
    coll = get_database().api_quota
    key = _day_key(user_id, now)
    if not block:
        await coll.update_one({"_id": key}, {"$inc": {"n": 1}}, upsert=True)
        return
    if limit <= 0:
        raise DailyLimit()
    try:
        await coll.update_one(
            {"_id": key, "n": {"$lt": limit}}, {"$inc": {"n": 1}}, upsert=True
        )
    except DuplicateKeyError:
        raise DailyLimit()


async def reserve(
    user_id: str, *, extra: bool, manual: bool, now: datetime | None = None
) -> str:
    """Take one request before calling. Returns "free" or "paid".

    The daily limit applies only to extra roles (a main-role search is never skipped), and counts
    extra and manual requests. Raises DailyLimit, or search_plan.MonthlyCapReached at a hard stop.
    """
    now = now or datetime.now(timezone.utc)
    cfg = await get_settings()
    counted = extra or manual
    if counted:
        await _count_day(user_id, cfg["per_user_daily_limit"], extra, now)
    coll = get_database().api_quota
    key = api_quota.month_key(SOURCE, now)
    free_cap, total_cap = cfg["monthly_free_cap"], cfg["monthly_total_cap"]
    doc, tier = None, None
    if free_cap > 0 and total_cap > 0:
        try:
            # A missing counter (month just started, or a document made by the plain counter)
            # still matches `$not $gte`; at the cap the upsert collides on _id: "at the cap".
            doc = await coll.find_one_and_update(
                {
                    "_id": key,
                    "free_used": {"$not": {"$gte": free_cap}},
                    "calls": {"$not": {"$gte": total_cap}},
                },
                {
                    "$inc": {"free_used": 1, "calls": 1},
                    "$set": {"updated_at": now},
                },
                upsert=True,
                return_document=True,
            )
            tier = "free"
        except DuplicateKeyError:
            pass
    if tier is None and cfg["allow_paid"] and total_cap > 0:
        try:
            doc = await coll.find_one_and_update(
                {"_id": key, "calls": {"$not": {"$gte": total_cap}}},
                {
                    "$inc": {
                        "paid_used": 1,
                        "calls": 1,
                        "spend_usd": settings.jsearch_price_per_request,
                    },
                    "$set": {"updated_at": now},
                },
                upsert=True,  # the first request of a month can already be a paid one
                return_document=True,
            )
            tier = "paid"
        except DuplicateKeyError:
            pass
    if tier is None:
        if counted:  # nothing was called: give the day's count back
            await coll.update_one({"_id": _day_key(user_id, now)}, {"$inc": {"n": -1}})
        raise search_plan.MonthlyCapReached()
    await _warn_if_due(key, doc, cfg)
    return tier


async def _warn_if_due(key: str, doc: dict, cfg: dict) -> None:
    cap = cfg["monthly_free_cap"]
    if cap <= 0 or doc.get("calls", 0) < cap * cfg["warn_at"] or doc.get("warned"):
        return
    res = await get_database().api_quota.update_one(
        {"_id": key, "warned": {"$ne": True}}, {"$set": {"warned": True}}
    )
    if res.modified_count:
        await se.alert_usage_warning(SOURCE)


# ── request log ─────────────────────────────────────────────────────────────


async def log_request(
    *,
    user_id: str,
    location: str,
    country: str,
    query: str,
    trigger: str,
    ok: bool,
    status: int | None,
    jobs_returned: int,
    jobs_new: int,
    tier: str,
    now: datetime | None = None,
) -> None:
    """One row per request. tier: free, paid, or cache (zero cost). Never raises."""
    try:
        db = get_database()
        if db.name not in _logged_index:
            await db.search_requests.create_index([("at", -1)])
            await db.search_requests.create_index([("user_id", 1), ("at", -1)])
            await db.search_requests.create_index("at", expireAfterSeconds=400 * 86400)
            _logged_index.add(db.name)
        await db.search_requests.insert_one(
            {
                "at": now or datetime.now(timezone.utc),
                "user_id": user_id,
                "provider": SOURCE,
                "location": location,
                "country": country,
                "query": query,
                "trigger": trigger,
                "ok": ok,
                "status": status,
                "jobs_returned": jobs_returned,
                "jobs_new": jobs_new,
                "tier": tier,
                "cost_usd": (
                    settings.jsearch_price_per_request if tier == "paid" else 0.0
                ),
            }
        )
    except Exception:  # a log problem must never break a search
        pass


# ── numbers for runs and for the admin ──────────────────────────────────────


def _days_left(now: datetime) -> int:
    return calendar.monthrange(now.year, now.month)[1] - now.day + 1


async def _month_doc(now: datetime) -> dict:
    return (
        await get_database().api_quota.find_one(
            {"_id": api_quota.month_key(SOURCE, now)}
        )
        or {}
    )


def _needed(now: datetime) -> dict[int, int]:
    """Requests a month needs, main role only, one fresh search a day (answers are kept 24 h)."""
    days = calendar.monthrange(now.year, now.month)[1]
    return {n: n * days for n in LOCATION_COUNTS}


def _run_out(doc: dict, cfg: dict, now: datetime) -> str | None:
    """The day we run out at the pace so far (scheduled and manual alike), or None."""
    calls = int(doc.get("calls", 0))
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    elapsed = max((now - start).total_seconds() / 86400, 0.25)
    if calls <= 0:
        return None
    if cfg["allow_paid"]:
        left = cfg["monthly_total_cap"] - calls
    else:
        left = min(
            cfg["monthly_free_cap"] - int(doc.get("free_used", calls)),
            cfg["monthly_total_cap"] - calls,
        )
    if left <= 0:
        return now.date().isoformat()
    when = now + timedelta(days=left / (calls / elapsed))
    return when.date().isoformat() if when.month == now.month else None


async def usage(now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    cfg = await get_settings()
    doc = await _month_doc(now)
    calls = int(doc.get("calls", 0))
    free_used = int(doc.get("free_used", calls - int(doc.get("paid_used", 0))))
    paid_used = int(doc.get("paid_used", 0))
    free_left = max(
        0, min(cfg["monthly_free_cap"] - free_used, cfg["monthly_total_cap"] - calls)
    )
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    failed = await get_database().search_requests.count_documents(
        {
            "provider": SOURCE,
            "at": {"$gte": month_start},
            "ok": False,
            "tier": {"$ne": "cache"},
        }
    )
    return {
        "month": f"{now:%Y-%m}",
        "month_reset": "calendar month (unconfirmed with OpenWeb Ninja)",
        "key_set": bool(settings.openwebninja_api_key),
        "requests_used": calls,
        "requests_failed": failed,
        "free_used": free_used,
        "free_cap": cfg["monthly_free_cap"],
        "free_left": free_left,
        "paid_used": paid_used,
        "spend_usd": round(float(doc.get("spend_usd", 0.0)), 4),
        "total_cap": cfg["monthly_total_cap"],
        "allow_paid": cfg["allow_paid"],
        "per_user_daily_limit": cfg["per_user_daily_limit"],
        "warn_at": cfg["warn_at"],
        "warning": cfg["monthly_free_cap"] > 0
        and calls >= cfg["monthly_free_cap"] * cfg["warn_at"],
        "days_left": _days_left(now),
        "per_day_allowance": free_left // _days_left(now),
        "run_out_date": _run_out(doc, cfg, now),
        "needed_per_month": _needed(now),
    }


async def extra_allowance(locations: int, now: datetime | None = None) -> int:
    """Extra-role requests this run may use: today's allowance (requests left / days left in the
    month) minus the main-role request every location needs. Never below 0."""
    u = await usage(now)
    room = u["per_day_allowance"] - locations
    return max(0, min(settings.extra_calls_per_source, room))
