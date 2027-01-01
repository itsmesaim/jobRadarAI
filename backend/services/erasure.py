"""Removing a user's data. One place, so "delete my account" and the admin's delete remove
the same things.

Kept on purpose, under the account id only (decision D5): `ai_usage_log` rows (token counts
and credits) and `customer_payments` rows (amount, credits, date). They are the books for what
the AI cost, what was charged and what was paid, and the admin earnings report reads them.
"""

from __future__ import annotations

import re

from services.data_reset import remove_from_jobs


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


async def forget_identity(db, user_id: str, email: str) -> None:
    """Take the name, email and searches out of the records that outlive an account."""
    await db.search_requests.delete_many({"user_id": user_id})
    await db.customer_payments.update_many(
        {"user_id": user_id}, {"$set": {"email": "", "name": "", "note": ""}}
    )
    if not email:
        return
    # The whole address only: "brien@x.com" is not inside "jbrien@x.com" or "o'brien@x.com".
    whole = re.compile(
        rf"(?<![\w.!#$%&'*+/=?^`{{|}}~-]){re.escape(email)}(?![\w-]|\.\w)",
        re.IGNORECASE,
    )
    async for row in db.admin_log.find({"detail": {"$regex": re.escape(email)}}):
        await db.admin_log.update_one(
            {"_id": row["_id"]},
            {"$set": {"detail": whole.sub(user_id, row["detail"])}},
        )


async def erase_user_data(db, user_id: str) -> dict:
    """Everything stored about the user except the books, then the account itself."""
    from bson import ObjectId

    jobs = await remove_from_jobs(db, user_id)
    messages = await db.support_messages.delete_many({"user_id": user_id})
    events = await db.ai_events.delete_many({"user_id": user_id})
    account = await db.users.find_one({"_id": ObjectId(user_id)}, {"email": 1})
    await forget_identity(db, user_id, (account or {}).get("email", ""))
    user = await db.users.delete_one({"_id": ObjectId(user_id)})
    return {
        "user": user.deleted_count,
        "jobs": jobs,
        "support_messages": messages.deleted_count,
        "ai_events": events.deleted_count,
    }
