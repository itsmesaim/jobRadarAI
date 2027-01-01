"""The "Reset my data" button: the account goes back to new. The sign-in, the credits, the counters
and the books stay, so nothing is ever given back."""

from __future__ import annotations

import re
import time
from datetime import datetime, timedelta, timezone

from bson import ObjectId
from pymongo.errors import DuplicateKeyError

from services.ai_models import ASSIGNED_FIELD, PURPOSE_USER_FIELDS
from services.limits import RESET_STALE_SECONDS, save_rating_count, task_running

WAIT = timedelta(hours=24)
# A crashed task is forgotten after this. The longest real one is a search (10 minutes).
STALE_SECONDS = RESET_STALE_SECONDS
PACK_STALE = timedelta(minutes=12)

# An allow-list: a field added later is the user's data until someone says otherwise.
KEEP = {
    # account and sign-in
    "_id", "name", "email", "password_hash", "token_version", "created_at",
    "privacy_accepted_at", "mfa", "mfa_pending", "last_login_at", "last_active_at",
    "suspended", "suspended_at", "suspended_reason",
    # credits, counters, limits, cooldowns, admin's notes
    "usage", "credits_topup", "plan", "promo_credits", "promo_packs", "credit_holds", "credit_hold_rev", "admin_overrides",
    "admin_notes", "last_rerate_at", "last_manual_rate_at", "last_crawl_at", "auto_crawl",
    "calibration_rev", "data_reset_at", "tasks",
    # a reset must not switch emails back on, or move the user's day (a new allowance)
    "email_reminders_enabled", "timezone",
}  # fmt: skip

_USER_ID = re.compile(r"(?<![0-9a-f])[0-9a-f]{24}(?![0-9a-f])")
# Where a job holds one user's data: {field}.{user} and {prefix}{user}{suffix}.
_MAPS = (
    "ratings", "rating_feedback", "job_threads", "apply_pack_cache",
    "apply_pack_generating",
)  # fmt: skip
_KEYS = (
    "status_{}", "status_at_{}", "hidden_{}", "rejection_reason_{}", "emailed_{}",
    "closed_{}_at", "reopened_{}_at", "level_ok_{}",
)  # fmt: skip


def jobs_holding(user_id: str) -> dict:
    """Every job with anything of this user's, their own or not."""
    fields = [f"{m}.{user_id}" for m in _MAPS] + [k.format(user_id) for k in _KEYS]
    return {"$or": [{"crawled_by": user_id}, *({f: {"$exists": True}} for f in fields)]}


def split_job(job: dict, user_id: str) -> tuple[dict, list[str], set[str]]:
    """(the job without other users' data, this user's field paths, the other users)."""
    view, mine, others = {}, [], set()
    for key, value in job.items():
        if key == "crawled_by":
            if value == user_id:
                view[key] = value
            elif _USER_ID.fullmatch(str(value or "")):
                others.add(value)
        elif found := _USER_ID.search(key):
            if found.group() == user_id:
                view[key] = value
                mine.append(key)
            else:
                others.add(found.group())
        elif key in _MAPS and isinstance(value, dict):
            others.update(k for k in value if k != user_id)
            if user_id in value:
                view[key] = {user_id: value[user_id]}
                mine.append(f"{key}.{user_id}")
        else:
            view[key] = value
    return view, mine, others


def _aware(at: datetime) -> datetime:
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def may_reset_at(user: dict) -> datetime | None:
    """When the next reset is allowed, or None for now."""
    last = user.get("data_reset_at")
    if not last or datetime.now(timezone.utc) >= _aware(last) + WAIT:
        return None
    return _aware(last) + WAIT


async def something_running(db, user: dict) -> bool:
    """A search, rating, pack or CV read that would write after the reset."""
    tasks = user.get("tasks") or {}
    if any(task_running(user, n, STALE_SECONDS) for n in tasks if n != "reset"):
        return True
    if any(h["until"] > time.time() for h in user.get("credit_holds") or []):
        return True  # any model call in flight
    since = datetime.now(timezone.utc) - PACK_STALE
    field = f"apply_pack_generating.{user['_id']}"
    return bool(await db.jobs.find_one({field: {"$gt": since}}, {"_id": 1}))


async def remove_from_jobs(db, user_id: str) -> int:
    """Take this user's data out of every job. A record that holds another user's data
    stays, under the id of one who still has an account. Returns how many job records were deleted.
    """
    deleted = 0
    async for job in db.jobs.find(jobs_holding(user_id)):
        _, mine, others = split_job(job, user_id)
        one = {"_id": job["_id"]}
        if not others:
            deleted += (await db.jobs.delete_one(one)).deleted_count
            continue
        update = {"$unset": dict.fromkeys(mine, "")} if mine else {}
        if job.get("crawled_by") == user_id:
            ids = [ObjectId(o) for o in others if ObjectId.is_valid(o)]
            live = await db.users.distinct("_id", {"_id": {"$in": ids}})
            update["$set"] = {"crawled_by": min(map(str, live or others))}
        try:
            await db.jobs.update_one(one, update)
        except DuplicateKeyError:  # the other user has their own copy of this link
            update["$set"] = {"crawled_by": f"shared:{job['_id']}"}
            await db.jobs.update_one(one, update)
    return deleted


async def reset_user_data(db, user: dict) -> int:
    """Returns how many job records were deleted."""
    user_id = str(user["_id"])
    # Today's ratings are partly counted from the jobs: save the count before they go.
    await save_rating_count(user)
    deleted = await remove_from_jobs(db, user_id)

    fresh = await db.users.find_one({"_id": ObjectId(user_id)})
    keep = set(KEEP)
    for purpose, fields in PURPOSE_USER_FIELDS.items():
        flag = ASSIGNED_FIELD.get(purpose)
        if flag and fresh.get(flag):  # the admin's choice, not a setting of the user's
            keep.update((*fields[:2], flag))
    update = {
        "$set": {"data_reset_at": datetime.now(timezone.utc)},
        # A rule rebuild started before this must not write its rules back.
        "$inc": {"calibration_rev": 1},
    }
    if gone := [k for k in fresh if k not in keep]:
        update["$unset"] = dict.fromkeys(gone, "")
    await db.users.update_one({"_id": fresh["_id"]}, update)
    return deleted
