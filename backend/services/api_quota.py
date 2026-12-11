"""Monthly call counter for a metered job API (the JSearch free plan allows 200 a month).

One Mongo document per source and month, `_id` like "jsearch:2026-12". `reserve` is atomic, so two
searches at once can never push the count past the cap. A new month starts a new document.
"""

from datetime import datetime, timezone

from pymongo.errors import DuplicateKeyError

from database import get_database


def month_key(source: str, now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    return f"{source}:{now:%Y-%m}"


async def reserve(source: str, cap: int, now: datetime | None = None) -> bool:
    """Count one call. False (and nothing counted) when the month is already at the cap."""
    if cap <= 0:
        return False
    coll = get_database().api_quota
    key = month_key(source, now)
    try:
        # The filter only matches while under the cap; with upsert, a full month would try to
        # insert a second document with the same _id and fail, which means "at the cap".
        await coll.update_one(
            {"_id": key, "calls": {"$lt": cap}},
            {"$inc": {"calls": 1}, "$set": {"updated_at": datetime.now(timezone.utc)}},
            upsert=True,
        )
    except DuplicateKeyError:
        return False
    return True


async def usage(source: str, cap: int, now: datetime | None = None) -> dict:
    doc = await get_database().api_quota.find_one({"_id": month_key(source, now)}) or {}
    used = int(doc.get("calls", 0))
    return {
        "month": month_key(source, now).split(":")[1],
        "used": used,
        "cap": cap,
        "remaining": max(0, cap - used),
    }
