"""
Freemium limits + usage tracking.

- Free users have low daily limits on searches, ratings, and AI tokens.
- Admin (specific email) bypasses all limits.
- Admin can manually override limits per user via admin panel.
- Usage is tracked in user doc: usage.searches, usage.ratings, usage.last_reset,
  usage.ai_daily, usage.ai_month
"""

import asyncio
import random
import re
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone, timedelta
from bson import ObjectId
from pymongo import ReturnDocument

from config import settings
from database import get_database
from services.ai_usage import format_ai_usage, still_live
from services.user_time import user_day_start_utc, user_today, utc_now
from services import plans, promos


def _current_month_key() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def _is_admin(user: dict) -> bool:
    admin_email = (settings.admin_email or "").strip().lower()
    user_email = (user.get("email") or "").strip().lower()
    return bool(admin_email) and user_email == admin_email


async def _get_fresh_user(user_id: str) -> dict:
    db = get_database()
    return await db.users.find_one({"_id": ObjectId(user_id)})


def _has_unlimited_access(user: dict) -> bool:
    if _is_admin(user):
        return True
    overrides = user.get("admin_overrides", {})
    if overrides.get("full_access"):
        return True
    full_until = overrides.get("full_access_until")
    if full_until:
        try:
            until = datetime.fromisoformat(full_until.replace("Z", "+00:00"))
            if datetime.now(timezone.utc) < until:
                return True
        except Exception:
            pass
    return False


async def _free_units(user: dict | None = None) -> tuple[int, int]:
    """What the user's plan gives in quota units: the free tier without a plan (falls back to
    config if the DB cannot be read)."""
    try:
        from services import ai_credits, plans

        plan = await plans.plan_of(user or {})
        if plan:
            unit = max(1, settings.credit_tokens)
            return plan["daily_credits"] * unit, plan["monthly_credits"] * unit
        t = await ai_credits.get_free_tier()
        return t["daily_units"], t["monthly_units"]
    except Exception:
        return settings.free_daily_token_limit, settings.free_monthly_token_limit


def _get_token_limits(
    user: dict, free: tuple[int, int] | None = None
) -> tuple[int, int]:
    """Return (daily_limit, monthly_limit). 0 means unlimited."""
    overrides = (user or {}).get("admin_overrides", {})
    daily = overrides.get("daily_token_limit")
    monthly = overrides.get("monthly_token_limit")
    free = free or (settings.free_daily_token_limit, settings.free_monthly_token_limit)
    # Missing or junk means the free amount. Only a stored 0 means unlimited.
    if not (isinstance(daily, int) and daily >= 0):
        daily = free[0]
    if not (isinstance(monthly, int) and monthly >= 0):
        monthly = free[1]
    return daily, monthly


def _effective_monthly_tokens(usage: dict) -> int:
    month = _current_month_key()
    ai_month = usage.get("ai_month", {})
    if ai_month.get("month") != month:
        return 0
    return int(ai_month.get("total_tokens", 0) or 0)


def to_credits(tokens: int | None) -> int:
    """Tokens shown to people as credits (1 credit = settings.credit_tokens)."""
    return int((tokens or 0) // max(1, settings.credit_tokens))


def ai_token_limit_message(kind: str, limit: int) -> str:
    when = "today. They reset at midnight" if kind == "daily" else "this month"
    return (
        f"You have used all your AI credits {when} "
        f"({to_credits(limit):,} credit{'' if to_credits(limit) == 1 else 's'}). Contact us for more."
    )


def _extra(quota: dict) -> int:
    """Units on top of the allowance: recharged ones and those from offers."""
    return quota.get("topup_tokens_remaining", 0) + quota.get(
        "promo_tokens_remaining", 0
    )


async def _pack_estimate_credits(user: dict) -> int | None:
    """Credits one pack is expected to use on THIS user's model at its real price.
    None when no estimate exists (the callers then use the old fixed figures)."""
    try:
        from services import ai_credits
        from services.ai_models import chosen_model

        provider, model = await chosen_model(user, "apply_pack")
        est = await ai_credits.estimate_credits("pack", provider, model)
        if est:
            return est["credits"]
    except Exception:
        pass
    return None


async def pack_cost_note(user: dict) -> str:
    """Plain-words cost of a tailored CV with what the user really has left."""
    if _has_unlimited_access(user):
        return "This is free for you."
    if promos.packs_left(await _get_fresh_user(str(user["_id"]))):
        return "This is free: you have an offer for a free CV."
    if not settings.credits_only:
        left = await get_remaining_apply_packs(user)
        return f"This uses 1 of your CV packs. You have {left} left today."
    typical = await _pack_estimate_credits(user) or to_credits(
        settings.apply_pack_typical_tokens
    )
    quota = await get_ai_token_quota(user)
    left = [
        r
        for r in (quota["daily_tokens_remaining"], quota["monthly_tokens_remaining"])
        if r is not None
    ]
    if not left:
        return f"This uses about {typical} of your AI credits."
    have = min(left) + _extra(quota)
    return (
        f"This uses about {typical} of your AI credits. "
        f"You have {to_credits(have):,} left."
    )


async def revise_rounds_allowed(user: dict) -> int:
    """How many revise passes a pack may use. At least 1 (the first fix is the point of
    the ATS check); each extra round costs about a third of a pack, so it is only
    allowed when the user has that much left on top of the pack itself."""
    cap = max(1, settings.apply_pack_max_revise_rounds)
    if cap == 1 or _has_unlimited_access(user) or not settings.credits_only:
        return cap
    quota = await get_ai_token_quota(user)
    left = [
        r
        for r in (quota["daily_tokens_remaining"], quota["monthly_tokens_remaining"])
        if r is not None
    ]
    if not left:
        return cap
    have = min(left) + _extra(quota)
    est = await _pack_estimate_credits(user)
    pack = est * settings.credit_tokens if est else settings.apply_pack_typical_tokens
    per_round = max(1, int(pack * 0.35))
    return max(1, min(cap, 1 + max(0, have - pack) // per_round))


async def check_apply_pack_credits(user: dict) -> tuple[bool, str]:
    """A tailored CV needs room to finish. Peek at what is left before starting."""
    if _has_unlimited_access(user):
        return True, ""
    quota = await get_ai_token_quota(user)
    left = [
        r
        for r in (quota["daily_tokens_remaining"], quota["monthly_tokens_remaining"])
        if r is not None
    ]
    have = (min(left) if left else 0) + _extra(quota)
    est = await _pack_estimate_credits(user)
    # Room to finish: the estimate for this user's model (a pro model needs more than a cheap one).
    need = (
        est * settings.credit_tokens if est else max(settings.apply_pack_min_tokens, 0)
    )
    if left and have < need:
        return False, (
            f"A tailored CV and cover letter needs about "
            f"{to_credits(need)} credits and you have "
            f"{to_credits(have)} left. Credits reset at midnight, or contact us for more."
        )
    return True, ""


def topup_remaining(user: dict) -> int:
    """Tokens left on a bought/granted top-up (lifetime or until expires_at)."""
    top = (user or {}).get("credits_topup") or {}
    exp = top.get("expires_at")
    if exp:
        try:
            if datetime.now(timezone.utc) >= datetime.fromisoformat(
                str(exp).replace("Z", "+00:00")
            ):
                return 0
        except ValueError:
            return 0
    return max(0, int(top.get("tokens", 0) or 0) - int(top.get("used", 0) or 0))


def topup_charge(
    user: dict, tokens: int, free_units: tuple[int, int] | None = None
) -> int:
    """How many of `tokens` this call must be charged to the top-up: only the part
    the free daily/monthly allowance cannot cover."""
    left = topup_remaining(user)
    if left <= 0 or tokens <= 0:
        return 0
    usage = (user or {}).get("usage", {})
    daily_limit, monthly_limit = _get_token_limits(user, free_units)
    free = []
    if daily_limit > 0:
        free.append(
            daily_limit - int(usage.get("ai_daily", {}).get("total_tokens", 0) or 0)
        )
    if monthly_limit > 0:
        free.append(monthly_limit - _effective_monthly_tokens(usage))
    free_left = (
        max(0, min(free)) if free else tokens
    )  # no cap at all: nothing to top up
    return min(left, max(0, tokens - free_left))


async def add_topup(
    user_id: str, tokens: int, months: int | None = None, key: str = ""
) -> dict:
    """Admin recharge. months=None is lifetime; otherwise valid for N x 30 days
    (extends an existing expiry, never shortens it). `key` is stored with the credits, so
    topup_has() can tell after an error whether they were added."""
    if tokens <= 0:
        raise ValueError("Credits must be positive.")
    users, me = get_database().users, {"_id": ObjectId(user_id)}
    # Written only if the balance is still the one that was read: a charge, a refund or
    # another top-up in between makes us read again.
    for attempt in range(200):
        user = await users.find_one(me, {"credits_topup": 1})
        if not user:
            return {}
        res = await users.update_one(
            {**me, "credits_topup": user.get("credits_topup")},
            {"$set": {"credits_topup": _topped_up(user, tokens, months, key)}},
        )
        if res.matched_count:
            return await get_user_usage(user_id)
        await asyncio.sleep(random.random() * min(attempt, 20) / 1000)
    raise RuntimeError("Credits could not be added: the account kept changing.")


async def topup_has(user_id: str, key: str) -> bool:
    """Whether the last top-up is the one made with `key`."""
    user = await get_database().users.find_one(
        {"_id": ObjectId(user_id)}, {"credits_topup.key": 1}
    )
    return ((user or {}).get("credits_topup") or {}).get("key") == key


def _topped_up(user: dict, tokens: int, months: int | None, key: str) -> dict:
    """The user's `credits_topup` with `tokens` more."""
    top = user.get("credits_topup") or {}
    # Expired (or used up) with an end date: nothing is carried over. Expired credits
    # must not come back with the next recharge.
    finished = bool(top.get("expires_at")) and topup_remaining(user) == 0
    expires = None
    if months:
        base = datetime.now(timezone.utc)
        old = top.get("expires_at")
        live = topup_remaining(user) > 0
        if live and not old:
            base = None  # a lifetime balance stays lifetime
        elif old and live:
            try:
                base = max(
                    base, datetime.fromisoformat(str(old).replace("Z", "+00:00"))
                )
            except ValueError:
                pass
        expires = (
            None if base is None else (base + timedelta(days=30 * months)).isoformat()
        )
    elif topup_remaining(user) > 0 and top.get("expires_at"):
        expires = None  # lifetime grant removes the expiry
    new = {**top, "expires_at": expires, "key": key}
    if finished:
        # A new bucket: a late refund must not lower what was used of this one.
        new |= {"tokens": tokens, "used": 0, "n": top.get("n", 0) + 1}
        if not still_live(top["expires_at"]):
            new["ended_n"] = top.get("n", 0)
    else:
        new["tokens"] = (top.get("tokens") or 0) + tokens
    return new


async def check_ai_token_quota(user: dict) -> tuple[bool, str]:
    """Peek at AI token usage vs per-user caps. Does not increment."""
    if _has_unlimited_access(user):
        return True, ""

    user_id = str(user.get("_id", ""))
    if user_id:
        user = await _get_fresh_user(user_id)
    if not user:
        return True, ""

    user = await promos.claim_live(await _reset_if_new_day(user))
    usage = user.get("usage", {})
    daily_used = int(usage.get("ai_daily", {}).get("total_tokens", 0) or 0)
    monthly_used = _effective_monthly_tokens(usage)
    daily_limit, monthly_limit = _get_token_limits(user, await _free_units(user))

    # Free allowance spent, but they have recharged credits or an offer.
    if topup_remaining(user) + promos.credits_left(user) > 0:
        return True, ""
    if daily_limit > 0 and daily_used >= daily_limit:
        return False, ai_token_limit_message("daily", daily_limit)
    if monthly_limit > 0 and monthly_used >= monthly_limit:
        return False, ai_token_limit_message("monthly", monthly_limit)
    return True, ""


# ── credit holds ─────────────────────────────────────────────
# A request holds its estimated cost on the user document before it calls a model, so
# parallel requests cannot all spend the same credit. Each call still charges its real
# cost (record_ai_usage); releasing the hold settles it. A hold left behind by a killed
# process stops counting after HOLD_SECONDS.
HOLD_SECONDS = 900
_BUSY = (
    "Your remaining credits are in use by another request. Try again when it finishes."
)


async def _hold_size(user: dict, operation: str) -> tuple[int, int]:
    """(tokens to hold, tokens that must be free to start)."""
    one = max(1, settings.credit_tokens)
    if operation.startswith("pack"):
        est = await _pack_estimate_credits(user)
        full = est * one if est else settings.apply_pack_typical_tokens
        if operation == "pack_part":  # rebuilding one half
            return max(one, full // 2), 1
        return full, est * one if est else max(settings.apply_pack_min_tokens, 1)
    if operation in ("rating", "chat"):
        try:
            from services import ai_credits
            from services.ai_models import chosen_model

            purpose = "job_chat" if operation == "chat" else "rating"
            est = await ai_credits.estimate_credits(
                operation, *(await chosen_model(user, purpose))
            )
            if est:
                return est["credits"] * one, 1
        except Exception:
            pass
    return one, 1


# "Reset my data" holds this task mark. A mark older than this is from a crash.
RESET_STALE_SECONDS = 600
_RESETTING = "Your data is being reset. Try again in a moment."


def not_resetting() -> dict:
    """Added to the filter of a write that starts work, so it cannot land during a reset."""
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=RESET_STALE_SECONDS)
    return {"tasks.reset": {"$not": {"$gte": cutoff}}}


async def reserve_credits(user: dict, operation: str) -> tuple[bool, str, str]:
    """Atomically hold credits. Returns (ok, message, hold_id). Release with release_credits."""
    if not user.get("_id"):
        return True, "", ""
    oid = ObjectId(str(user["_id"]))
    stored = await _get_fresh_user(str(oid))
    if task_running(stored, "reset", RESET_STALE_SECONDS):
        return False, _RESETTING, ""
    if not stored or _has_unlimited_access(user):
        return True, "", ""
    stored = await promos.claim_live(stored)
    if operation == "pack":
        free_pack = await promos.take_pack(stored)
        if free_pack:
            return True, "", free_pack
    size, need = await _hold_size(user, operation)
    free_units = await _free_units(stored)
    users = get_database().users
    hold_id = uuid.uuid4().hex
    # Compare-and-swap on credit_hold_rev: a parallel reserve or release makes us re-read.
    for _ in range(50):
        fresh = await _get_fresh_user(str(oid))
        if not fresh:
            return True, "", ""
        if task_running(fresh, "reset", RESET_STALE_SECONDS):
            return False, _RESETTING, ""
        fresh = await _reset_if_new_day(fresh)
        usage = fresh.get("usage", {})
        daily_limit, monthly_limit = _get_token_limits(fresh, free_units)
        left = []
        if daily_limit > 0:
            used = int(usage.get("ai_daily", {}).get("total_tokens", 0) or 0)
            left.append(("daily", daily_limit, max(0, daily_limit - used)))
        if monthly_limit > 0:
            used = _effective_monthly_tokens(usage)
            left.append(("monthly", monthly_limit, max(0, monthly_limit - used)))
        if not left:
            return True, "", ""  # no cap at all
        kind, limit, free = min(left, key=lambda x: x[2])
        have = free + topup_remaining(fresh) + promos.credits_left(fresh)
        now = time.time()
        live = [h for h in fresh.get("credit_holds") or [] if h["until"] > now]
        available = have - sum(h["tokens"] for h in live)
        if available < need:
            if have >= need:
                return False, _BUSY, ""
            if operation == "pack":
                return (
                    False,
                    (
                        f"A tailored CV and cover letter needs about "
                        f"{to_credits(need)} credits and you have "
                        f"{to_credits(have)} left. Credits reset at midnight, or contact us for more."
                    ),
                    "",
                )
            return False, ai_token_limit_message(kind, limit), ""
        hold = {"id": hold_id, "tokens": size, "until": now + HOLD_SECONDS}
        res = await users.update_one(
            {
                "_id": oid,
                "credit_hold_rev": fresh.get("credit_hold_rev"),
                **not_resetting(),
            },
            {"$set": {"credit_holds": live + [hold]}, "$inc": {"credit_hold_rev": 1}},
        )
        if res.modified_count:
            return True, "", hold_id
        await asyncio.sleep(0.01)
    return False, _BUSY, ""


async def release_credits(user_id: str, hold_id: str) -> None:
    if not hold_id or promos.is_free_pack(hold_id):
        return
    await get_database().users.update_one(
        {"_id": ObjectId(user_id)},
        {"$pull": {"credit_holds": {"id": hold_id}}, "$inc": {"credit_hold_rev": 1}},
    )


class CreditHold:
    def __init__(self, ok: bool, message: str):
        self.ok, self.message = ok, message
        self.busy = message == _BUSY  # credits are left, but other requests hold them
        self.failed = False  # set it to refund a failure that does not raise


@asynccontextmanager
async def credit_hold(user: dict, operation: str):
    """Hold credits around model calls. Refunds what was charged if the block raises or
    sets `failed`. Check `.ok` before calling a model."""
    from services.ai_usage import refund_ai_usage, start_ledger

    ok, message, hold_id = await reserve_credits(user, operation)
    hold = CreditHold(ok, message)
    ledger = start_ledger()
    user_id = str(user.get("_id", ""))

    async def settle() -> None:
        try:
            if hold.failed:
                await refund_ai_usage(user_id, ledger)
        finally:
            await release_credits(user_id, hold_id)

    try:
        yield hold
    except BaseException:
        hold.failed = True
        raise
    finally:
        await asyncio.shield(settle())  # a closed browser must not skip the release


async def get_ai_token_quota(user: dict) -> dict:
    """Token usage + limits for admin panel and debugging."""
    unlimited = _has_unlimited_access(user)
    user_id = str(user.get("_id", ""))
    if user_id:
        user = await _get_fresh_user(user_id)
    user = await _reset_if_new_day(user or {})
    usage = (user or {}).get("usage", {})
    daily_used = int(usage.get("ai_daily", {}).get("total_tokens", 0) or 0)
    monthly_used = _effective_monthly_tokens(usage)

    if unlimited:
        return {
            "daily_tokens_used": daily_used,
            "monthly_tokens_used": monthly_used,
            "daily_token_limit": 0,
            "monthly_token_limit": 0,
            "daily_tokens_remaining": None,
            "monthly_tokens_remaining": None,
            "topup_tokens_remaining": 0,
            "promo_tokens_remaining": 0,
            "promo_expires_at": None,
            "topup_expires_at": None,
            "unlimited": True,
        }

    daily_limit, monthly_limit = _get_token_limits(user or {}, await _free_units(user))
    daily_remaining = None if daily_limit == 0 else max(0, daily_limit - daily_used)
    monthly_remaining = (
        None if monthly_limit == 0 else max(0, monthly_limit - monthly_used)
    )

    return {
        "daily_tokens_used": daily_used,
        "monthly_tokens_used": monthly_used,
        "daily_token_limit": daily_limit,
        "monthly_token_limit": monthly_limit,
        "daily_tokens_remaining": daily_remaining,
        "monthly_tokens_remaining": monthly_remaining,
        "topup_tokens_remaining": topup_remaining(user or {}),
        "promo_tokens_remaining": promos.credits_left(user or {}),
        "promo_expires_at": promos.ends_at(user or {}),
        "topup_expires_at": ((user or {}).get("credits_topup") or {}).get("expires_at"),
        "unlimited": False,
    }


def _utc(at: datetime) -> datetime:
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


async def _reset_if_new_day(user: dict) -> dict:
    """Give the next daily allowance: when the calendar date in the user's own timezone moves
    on, or 24 hours after the last one (a user who travelled west would wait longer).

    `usage.last_reset` holds the date that was given, as midnight UTC of that date, and
    `usage.reset_at` the moment. Each allowance uses up at least one date, also the one that
    came after 24 hours, so changing the timezone setting never gives more than one a day.
    Older `last_reset` values hold the local midnight instant; adding 12 hours reads the
    date from both (not for UTC+13 and +14: one extra day, once)."""
    db = get_database()
    now, day = utc_now(), user_today(user)
    usage = user.get("usage", {})
    stored = usage.get("last_reset")
    if isinstance(stored, datetime):
        # Naive datetimes are UTC (common with old Mongo data)
        last_reset = _utc(stored)
        given = (last_reset + timedelta(hours=12)).date()
        if day <= given:
            if now - _utc(usage.get("reset_at") or last_reset) < timedelta(hours=24):
                return user
            day = given + timedelta(days=1)
    today = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)

    # Conditional reset: only while last_reset is still the one that was read.
    # Parallel first-of-day requests all read the old last_reset; without this
    # guard a late one re-zeroed counters that earlier ones had already reserved
    # (5 of 6 got through, limit 3).
    res = await db.users.update_one(
        {
            "_id": ObjectId(user["_id"]),
            "usage.last_reset": stored,
        },
        {
            "$set": {
                "usage.searches": 0,
                "usage.ratings": 0,
                "usage.cv_uploads": 0,
                "usage.apply_packs": 0,
                "usage.chat_messages": 0,
                "usage.reminder_emails": 0,
                "usage.last_reset": today,
                "usage.reset_at": now,
                "usage.ai_daily": {
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                    "embedding_tokens": 0,
                    "llm_calls": 0,
                    "embedding_calls": 0,
                    "estimated_cost_usd": 0.0,
                },
            }
        },
    )
    if res.matched_count == 0:
        # Another request already reset today and may have taken slots.
        return await _get_fresh_user(str(user["_id"]))
    user.setdefault("usage", {})["searches"] = 0
    user["usage"]["ratings"] = 0
    user["usage"]["cv_uploads"] = 0
    user["usage"]["apply_packs"] = 0
    user["usage"]["chat_messages"] = 0
    user["usage"]["reminder_emails"] = 0
    user["usage"]["last_reset"] = today
    user["usage"]["reset_at"] = now
    user["usage"]["ai_daily"] = {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "embedding_tokens": 0,
        "llm_calls": 0,
        "embedding_calls": 0,
        "estimated_cost_usd": 0.0,
    }
    return user


async def _reserve_slot(user_id, field: str, limit: int) -> int | None:
    """Atomically +1 a daily counter only while it is under limit. Returns the new
    count, or None when full. One guarded update, so parallel clicks (double-click,
    two tabs) can't all pass a separate read-then-$inc check."""
    db = get_database()
    doc = await db.users.find_one_and_update(
        {
            "_id": ObjectId(user_id),
            "$or": [{field: {"$exists": False}}, {field: {"$lt": limit}}],
        },
        {"$inc": {field: 1}},
        return_document=ReturnDocument.AFTER,
        projection={field: 1},
    )
    if not doc:
        return None
    value = doc
    for part in field.split("."):
        value = value.get(part, {})
    return int(value or 0)


async def check_and_increment_search(user: dict) -> tuple[bool, str, int]:
    """
    Returns: (allowed, message, remaining)
    """
    if _has_unlimited_access(user):
        return True, "Unlimited access", -1

    token_ok, token_msg = await check_ai_token_quota(user)
    if not token_ok:
        return False, token_msg, 0

    user_id = str(user.get("_id", ""))
    if user_id:
        user = await _get_fresh_user(user_id)
    user = await _reset_if_new_day(user)
    usage = user.get("usage", {})
    current = usage.get("searches", 0)
    limit = plans.search_limit(user, await plans.plan_of(user))

    if current >= limit:
        return (
            False,
            f"Search limit reached ({limit}/day). Contact us for more access.",
            0,
        )

    used = await _reserve_slot(user["_id"], "usage.searches", limit)
    if used is None:
        return (
            False,
            f"Search limit reached ({limit}/day). Contact us for more access.",
            0,
        )
    return True, "", limit - used


# Mirrors services.rating (RATING_IN_PROGRESS, _NON_BILLABLE_VERDICT_PREFIXES);
# rating imports this module, so they cannot be imported here.
RATING_IN_PROGRESS = "__rating_in_progress__"
_NON_BILLABLE_VERDICT = re.compile(
    r"^(Rating failed|No CV uploaded|JD text too short|Hard filter:)"
)


def rating_limit_message(limit: int) -> str:
    return f"Free rating limit reached ({limit}/day). Contact us for more access."


async def count_ratings_today(user: dict) -> int:
    """How many jobs this user actually received a rating for today, in
    their own timezone (must match the boundary _reset_if_new_day uses)."""
    db = get_database()
    user_id = str(user.get("_id", ""))
    today = user_day_start_utc(user)
    return await db.jobs.count_documents(
        {
            f"ratings.{user_id}.rated_at": {"$gte": today},
            # In-flight placeholders and refunded failures carry rated_at too;
            # counting them made a batch of 5 look like 10 used.
            f"ratings.{user_id}.verdict": {
                "$ne": RATING_IN_PROGRESS,
                "$not": _NON_BILLABLE_VERDICT,
            },
        }
    )


async def _sync_ratings_counter(user_id: str, actual: int) -> None:
    db = get_database()
    await db.users.update_one(
        {"_id": ObjectId(user_id)},
        # $max, not $set: never lower a counter parallel requests already raised.
        {"$max": {"usage.ratings": actual}},
    )


async def _effective_ratings_used(user: dict, usage: dict) -> int:
    """Max of stored counter and real rated-job count - fixes drift after failed increments."""
    user_id = str(user.get("_id", ""))
    counter = int(usage.get("ratings", 0) or 0)
    db_count = await count_ratings_today(user)
    effective = max(counter, db_count)
    if db_count > counter:
        await _sync_ratings_counter(user_id, db_count)
    return effective


async def save_rating_count(user: dict) -> None:
    """Put today's ratings in the stored counter, before the jobs they are counted from go."""
    user = await _reset_if_new_day(user)
    await _effective_ratings_used(user, user.get("usage", {}))


async def get_remaining_ratings(user: dict) -> int:
    """Peek rating quota without consuming (does not include token caps)."""
    user_id = str(user.get("_id", ""))
    if user_id:
        user = await _get_fresh_user(user_id)
    if _has_unlimited_access(user) or settings.credits_only:
        return 9999

    user = await _reset_if_new_day(user)
    usage = user.get("usage", {})
    user_id = str(user.get("_id", ""))
    current = await _effective_ratings_used(user, usage)
    overrides = user.get("admin_overrides", {})
    limit = overrides.get("rating_limit", settings.free_rating_limit)
    return max(0, limit - current)


async def check_and_increment_rating(
    user: dict, jobs_to_rate: int = 1
) -> tuple[bool, str, int]:
    """
    For rating jobs. Returns (allowed, message, remaining)
    """
    if _has_unlimited_access(user):
        return True, "Unlimited access", -1

    token_ok, token_msg = await check_ai_token_quota(user)
    if not token_ok:
        return False, token_msg, 0
    if settings.credits_only:
        return True, "", -1

    user_id = str(user.get("_id", ""))
    if user_id:
        user = await _get_fresh_user(user_id)
    user = await _reset_if_new_day(user)
    usage = user.get("usage", {})
    overrides = user.get("admin_overrides", {})
    limit = overrides.get("rating_limit", settings.free_rating_limit)

    current = await _effective_ratings_used(user, usage)
    if current + jobs_to_rate > limit:
        return (
            False,
            rating_limit_message(limit),
            max(0, limit - current),
        )

    db = get_database()
    max_before_inc = limit - jobs_to_rate
    result = await db.users.find_one_and_update(
        {
            "_id": ObjectId(user["_id"]),
            "$or": [
                {"usage.ratings": {"$exists": False}},
                {"usage.ratings": {"$lte": max_before_inc}},
            ],
        },
        {"$inc": {"usage.ratings": jobs_to_rate}},
        return_document=ReturnDocument.AFTER,
    )
    if not result:
        # Re-check against DB truth in case counter was behind
        current = await _effective_ratings_used(user, usage)
        return (
            False,
            rating_limit_message(limit),
            max(0, limit - current),
        )

    new_used = int(result.get("usage", {}).get("ratings", 0) or 0)
    remaining = max(0, limit - new_used)
    return True, "", remaining


def apply_pack_limit_message(limit: int) -> str:
    if limit <= 0:
        return "Apply pack is a premium feature. Contact us for full access."
    return (
        f"Free apply pack limit reached ({limit}/day). Contact us for premium access."
    )


async def get_remaining_apply_packs(user: dict) -> int:
    if _has_unlimited_access(user) or settings.credits_only:
        return 9999
    user_id = str(user.get("_id", ""))
    if user_id:
        user = await _get_fresh_user(user_id)
    user = await _reset_if_new_day(user)
    overrides = user.get("admin_overrides", {})
    limit = overrides.get("apply_pack_limit", settings.free_apply_pack_limit)
    if limit <= 0:
        return 0
    used = int(user.get("usage", {}).get("apply_packs", 0) or 0)
    return max(0, limit - used)


async def check_and_increment_apply_pack(user: dict) -> tuple[bool, str, int]:
    """Returns (allowed, message, remaining). Premium = unlimited."""
    if _has_unlimited_access(user):
        return True, "", -1

    token_ok, token_msg = await check_ai_token_quota(user)
    if not token_ok:
        return False, token_msg, 0
    if settings.credits_only:
        ok, msg = await check_apply_pack_credits(user)
        return (True, "", -1) if ok else (False, msg, 0)

    user_id = str(user.get("_id", ""))
    if user_id:
        user = await _get_fresh_user(user_id)
    user = await _reset_if_new_day(user)
    usage = user.get("usage", {})
    overrides = user.get("admin_overrides", {})
    limit = int(overrides.get("apply_pack_limit", settings.free_apply_pack_limit) or 0)
    current = int(usage.get("apply_packs", 0) or 0)

    if limit <= 0:
        return False, apply_pack_limit_message(0), 0

    if current >= limit:
        return False, apply_pack_limit_message(limit), 0

    used = await _reserve_slot(user["_id"], "usage.apply_packs", limit)
    if used is None:
        return False, apply_pack_limit_message(limit), 0
    return True, "", limit - used


async def refund_apply_pack(user_id: str) -> None:
    """Refund quota if generation failed after increment."""
    if not user_id or settings.credits_only:
        return
    db = get_database()
    user = await db.users.find_one({"_id": ObjectId(user_id)}, {"usage.apply_packs": 1})
    current = int((user or {}).get("usage", {}).get("apply_packs", 0) or 0)
    if current > 0:
        await db.users.update_one(
            {"_id": ObjectId(user_id)},
            {"$inc": {"usage.apply_packs": -1}},
        )


def chat_limit_message(limit: int) -> str:
    return f"Daily job chat limit reached ({limit} AI replies/day). It resets tomorrow."


async def check_and_increment_chat(user: dict) -> tuple[bool, str]:
    """Reserve one AI chat reply for today. Refund with refund_chat on failure."""
    if _has_unlimited_access(user):
        return True, ""
    token_ok, token_msg = await check_ai_token_quota(user)
    if not token_ok:
        return False, token_msg
    if settings.credits_only:
        return True, ""
    user_id = str(user.get("_id", ""))
    fresh = await _get_fresh_user(user_id) if user_id else None
    if not fresh:
        return True, ""
    user = await _reset_if_new_day(fresh)
    overrides = user.get("admin_overrides", {})
    limit = int(
        overrides.get("chat_message_limit", settings.free_chat_message_limit) or 0
    )
    if limit <= 0:
        return True, ""  # 0 = no message cap; the token cap still applies
    if await _reserve_slot(user["_id"], "usage.chat_messages", limit) is None:
        return False, chat_limit_message(limit)
    return True, ""


CRAWL_STALE_SECONDS = (
    600  # a crawl that never released its lock is forgotten after 10 min
)


async def claim_task(user_id: str, name: str, stale_seconds: int) -> bool:
    """Atomically mark one background job as running for this user. False means
    one is already running, or the user's data is being reset (survives refreshes,
    other tabs and other workers)."""
    now = datetime.now(timezone.utc)
    field = f"tasks.{name}"
    got = await get_database().users.find_one_and_update(
        {
            "_id": ObjectId(user_id),
            "$or": [
                {field: {"$exists": False}},
                {field: None},
                {field: {"$lt": now - timedelta(seconds=stale_seconds)}},
            ],
            **({} if name == "reset" else not_resetting()),
        },
        {"$set": {field: now}},
    )
    return got is not None


async def release_task(user_id: str, name: str) -> None:
    await get_database().users.update_one(
        {"_id": ObjectId(user_id)}, {"$unset": {f"tasks.{name}": ""}}
    )


def task_running(user: dict, name: str, stale_seconds: int) -> bool:
    started = ((user or {}).get("tasks") or {}).get(name)
    if not started:
        return False
    if started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - started).total_seconds() < stale_seconds


async def refund_search(user_id: str) -> None:
    """A search that crashed must not cost one of the day's searches."""
    if not user_id:
        return
    await get_database().users.update_one(
        {"_id": ObjectId(user_id), "usage.searches": {"$gt": 0}},
        {"$inc": {"usage.searches": -1}},
    )


async def _refund_slot(user_id: str, field: str) -> None:
    """Give back one daily slot whose AI call failed (never below zero)."""
    if not user_id or settings.credits_only:
        return
    await get_database().users.update_one(
        {"_id": ObjectId(user_id), field: {"$gt": 0}}, {"$inc": {field: -1}}
    )


async def refund_chat(user_id: str) -> None:
    await _refund_slot(user_id, "usage.chat_messages")


async def refund_cv_upload(user_id: str) -> None:
    """A parse that failed (bad file, provider down) must not cost an upload."""
    await _refund_slot(user_id, "usage.cv_uploads")


async def refund_rating(user_id: str, count: int = 1) -> None:
    """Undo a rating quota increment when a reserved slot did not produce a billable rating."""
    if not user_id or count <= 0 or settings.credits_only:
        return
    db = get_database()
    user = await db.users.find_one({"_id": ObjectId(user_id)}, {"usage.ratings": 1})
    current = int((user or {}).get("usage", {}).get("ratings", 0) or 0)
    refund = min(count, current)
    if refund > 0:
        await db.users.update_one(
            {"_id": ObjectId(user_id)},
            {"$inc": {"usage.ratings": -refund}},
        )


async def get_user_usage(user_id: str) -> dict:
    """For admin panel and frontend."""
    db = get_database()
    user = await db.users.find_one({"_id": ObjectId(user_id)})
    if not user:
        return {}

    user = await _reset_if_new_day(user)
    overrides = user.get("admin_overrides", {})
    usage = user.get("usage", {})
    token_quota = await get_ai_token_quota(user)
    ratings_used = await _effective_ratings_used(user, usage)
    plan = await plans.plan_of(user)

    return {
        "email": user.get("email"),
        "searches_used": usage.get("searches", 0),
        "ratings_used": ratings_used,
        "search_limit": plans.search_limit(user, plan),
        "plan_id": str(plan["_id"]) if plan else None,
        "plan_name": plan["name"] if plan else None,
        "plan_until": (user.get("plan") or {}).get("until") if plan else None,
        "promo_credits_remaining": to_credits(token_quota["promo_tokens_remaining"]),
        "free_packs": promos.packs_left(user),
        "rating_limit": (
            9999
            if settings.credits_only
            else overrides.get("rating_limit", settings.free_rating_limit)
        ),
        "apply_packs_used": usage.get("apply_packs", 0),
        "apply_pack_limit": (
            9999
            if settings.credits_only
            else overrides.get("apply_pack_limit", settings.free_apply_pack_limit)
        ),
        "credits_only": settings.credits_only,
        "credit_tokens": settings.credit_tokens,
        "daily_credits_used": to_credits(token_quota["daily_tokens_used"]),
        "daily_credits_limit": to_credits(token_quota["daily_token_limit"]),
        "daily_credits_remaining": (
            None
            if token_quota["daily_tokens_remaining"] is None
            else to_credits(token_quota["daily_tokens_remaining"])
        ),
        "monthly_credits_remaining": (
            None
            if token_quota["monthly_tokens_remaining"] is None
            else to_credits(token_quota["monthly_tokens_remaining"])
        ),
        "apply_pack_min_credits": to_credits(settings.apply_pack_min_tokens),
        "topup_credits_remaining": to_credits(token_quota["topup_tokens_remaining"]),
        "topup_expires_at": token_quota["topup_expires_at"],
        "full_access": bool(overrides.get("full_access")) or _is_admin(user),
        "full_access_until": overrides.get("full_access_until"),
        "is_admin": _is_admin(user),
        "last_reset": usage.get("last_reset"),
        "admin_notes": user.get("admin_notes", ""),
        "ai_usage": format_ai_usage(user),
        "last_login_at": user.get("last_login_at"),
        "last_active_at": user.get("last_active_at"),
        "last_search_at": user.get("last_crawl_at"),
        "last_manual_rate_at": user.get("last_manual_rate_at"),
        "suspended": bool(user.get("suspended")),
        "suspended_reason": user.get("suspended_reason", ""),
        "suspended_at": user.get("suspended_at"),
        "rating_provider": user.get("rating_provider", ""),
        "rating_model": user.get("rating_model", ""),
        "rating_model_request": user.get("rating_model_request"),
        "apply_pack_provider": user.get("apply_pack_provider", ""),
        "apply_pack_model": user.get("apply_pack_model", ""),
        "apply_pack_model_request": user.get("apply_pack_model_request"),
        "cv_parsing_provider": user.get("cv_parsing_provider", ""),
        "cv_parsing_model": user.get("cv_parsing_model", ""),
        "cv_parsing_model_request": user.get("cv_parsing_model_request"),
        **token_quota,
    }


async def admin_update_user_limits(
    user_id: str,
    search_limit: int = None,
    rating_limit: int = None,
    daily_token_limit: int = None,
    monthly_token_limit: int = None,
    notes: str = None,
    full_access: bool = None,
    full_access_duration_hours: int = None,  # e.g. 12 or 24 for temporary
    reset_limits: bool = False,
):
    """Admin manually sets access for a user (freemium control).
    full_access_duration_hours: grant temporary full access for N hours.
    """
    db = get_database()
    updates = {}
    # NOTE: full_access / full_access_until are the ONLY source of truth for
    # unlimited access (see _has_unlimited_access). Do NOT also stamp
    # search_limit/rating_limit/token_limit overrides to 9999/0 here - those
    # are separate, persistent fields with no expiry of their own, so once
    # written they silently keep granting unlimited access forever, even
    # after full_access_until has passed (this was a real bug: a 12h grant
    # kept a user unlimited for days because the 9999 override never got
    # cleaned up).
    if full_access_duration_hours is not None and full_access_duration_hours > 0:
        until = datetime.now(timezone.utc) + timedelta(hours=full_access_duration_hours)
        updates["admin_overrides.full_access_until"] = until.isoformat()
        updates["admin_overrides.full_access"] = False  # use until instead
    elif full_access is not None:
        updates["admin_overrides.full_access"] = full_access
        updates["admin_overrides.full_access_until"] = None
    if search_limit is not None:
        updates["admin_overrides.search_limit"] = search_limit
    if rating_limit is not None:
        updates["admin_overrides.rating_limit"] = rating_limit
    if daily_token_limit is not None:
        updates["admin_overrides.daily_token_limit"] = daily_token_limit
    if monthly_token_limit is not None:
        updates["admin_overrides.monthly_token_limit"] = monthly_token_limit
    if notes is not None:
        updates["admin_notes"] = notes

    unset = {}
    if (
        reset_limits
    ):  # no override stored means the free tier, also when it changes later
        for name in (
            "search_limit",
            "rating_limit",
            "apply_pack_limit",
            "daily_token_limit",
            "monthly_token_limit",
        ):
            updates.pop(f"admin_overrides.{name}", None)
            unset[f"admin_overrides.{name}"] = ""
        unset["plan"] = ""

    change = {k: v for k, v in (("$set", updates), ("$unset", unset)) if v}
    if change:
        await db.users.update_one({"_id": ObjectId(user_id)}, change)
    return await get_user_usage(user_id)


async def check_and_increment_cv_upload(user: dict) -> tuple[bool, str]:
    """Prevent CV upload spam - each upload triggers an LLM parse. Returns (allowed, message)."""
    if _has_unlimited_access(user) or settings.credits_only:
        return True, ""  # credits mode: the parse is paid for from the AI allowance

    user_id = str(user.get("_id", ""))
    if user_id:
        user = await _get_fresh_user(user_id)
    user = await _reset_if_new_day(user)
    usage = user.get("usage", {})
    current = int(usage.get("cv_uploads", 0) or 0)
    limit = settings.free_cv_upload_limit

    if current >= limit:
        return (
            False,
            f"CV upload limit reached ({limit}/day). Try again tomorrow.",
        )

    if await _reserve_slot(user["_id"], "usage.cv_uploads", limit) is None:
        return False, f"CV upload limit reached ({limit}/day). Try again tomorrow."
    return True, ""


async def admin_list_users(page: int = 1, limit: int = 50):
    """For admin panel to see all users and their usage."""
    db = get_database()
    skip = (page - 1) * limit
    cursor = db.users.find({}).sort("created_at", -1).skip(skip).limit(limit)
    users = await cursor.to_list(length=limit)

    result = []
    for u in users:
        usage = await get_user_usage(str(u["_id"]))
        result.append(
            {
                "id": str(u["_id"]),
                "name": u.get("name"),
                "email": u.get("email"),
                "created_at": u.get("created_at"),
                **usage,
            }
        )
    total = await db.users.count_documents({})
    return {"users": result, "total": total, "page": page}
