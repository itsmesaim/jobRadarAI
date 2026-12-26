"""Removing a user's data. One place, so "delete my account" and the admin's delete remove
the same things.

Kept on purpose: `ai_usage_log` rows (user id and token counts only, no email or text). They
are the books for what the AI cost and what was charged, and the admin earnings report reads
them.
"""

from __future__ import annotations


async def erase_cv(db, user_id: str) -> int:
    """The CV, its embedding, the summary taken from it, and every tailored pack built from
    it (a pack holds the CV's text). Returns how many jobs had a pack."""
    from bson import ObjectId

    await db.users.update_one(
        {"_id": ObjectId(user_id)},
        {"$unset": {"cv": "", "cv_embedding": "", "about_me_from_cv": ""}},
    )
    res = await db.jobs.update_many(
        {"crawled_by": user_id, f"apply_pack_cache.{user_id}": {"$exists": True}},
        {"$unset": {f"apply_pack_cache.{user_id}": ""}},
    )
    return res.modified_count


async def erase_user_data(db, user_id: str) -> dict:
    """Everything stored about the user except the cost ledger, then the account itself."""
    from bson import ObjectId

    jobs = await db.jobs.delete_many({"crawled_by": user_id})
    messages = await db.support_messages.delete_many({"user_id": user_id})
    events = await db.ai_events.delete_many({"user_id": user_id})
    user = await db.users.delete_one({"_id": ObjectId(user_id)})
    return {
        "user": user.deleted_count,
        "jobs": jobs.deleted_count,
        "support_messages": messages.deleted_count,
        "ai_events": events.deleted_count,
    }
