"""Accounts deleted before this fix left name, email and searches behind. Removes them.

    cd backend
    uv run python scripts/erase_leftovers.py           # counts them, changes nothing
    uv run python scripts/erase_leftovers.py --apply

Payments stay, under the account id only.
"""

import asyncio
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from bson import ObjectId  # noqa: E402

from database import (
    close_mongo_connection,
    connect_to_mongo,
    get_database,
)  # noqa: E402
from services.erasure import forget_identity  # noqa: E402

# The account's address as routes/admin.py writes it: "<email>: ..." or "replied to <email>".
_SUBJECT = re.compile(r"^(?:replied to )?([^\s:]+@[^\s:]+)(?=:|$)")


async def erase_leftovers(db, *, apply: bool) -> int:
    """How many deleted accounts still had something of theirs stored."""
    found: dict[str, str] = {}  # account id -> email, "" when not known
    for user_id in await db.search_requests.distinct("user_id"):
        found[user_id] = ""
    named = {"$or": [{f: {"$nin": ["", None]}} for f in ("email", "name", "note")]}
    async for row in db.customer_payments.find(named):
        found[row["user_id"]] = row.get("email") or ""
    for user_id in list(found):
        if not ObjectId.is_valid(user_id or "") or await db.users.find_one(
            {"_id": ObjectId(user_id)}, {"_id": 1}
        ):
            del found[user_id]
    if apply:
        for user_id, email in found.items():
            # An address that signed up again keeps its own log lines.
            if email and await db.users.find_one({"email": email}, {"_id": 1}):
                email = ""
            await forget_identity(db, user_id, email)
    # People who deleted their own account left no audit line of the deletion, so
    # every address the log names is checked against the live accounts.
    live = {
        (u.get("email") or "").lower() async for u in db.users.find({}, {"email": 1})
    }
    seen = {email.lower() for email in found.values()}  # counted above
    extra = 0
    async for row in db.admin_log.find({"detail": {"$regex": "@"}}):
        hit = _SUBJECT.match(row["detail"])
        if not hit or hit[1].lower() in live | seen:
            continue
        # Again, just before the change: they may have signed up since `live` was read.
        if await db.users.find_one({"email": hit[1].lower()}, {"_id": 1}):
            continue
        seen.add(hit[1].lower())
        extra += 1
        if apply:
            await forget_identity(db, "deleted account", hit[1])
    return len(found) + extra


async def main() -> None:
    apply = "--apply" in sys.argv[1:]
    await connect_to_mongo()
    try:
        n = await erase_leftovers(get_database(), apply=apply)
    finally:
        await close_mongo_connection()
    done = "Cleaned" if apply else "Would clean (run again with --apply)"
    print(f"{done}: {n} deleted account(s).")


if __name__ == "__main__":
    asyncio.run(main())
