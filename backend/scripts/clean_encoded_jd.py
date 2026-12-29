"""Decode HTML-escaped job text stored before the _clean_html fix (2026-12-08).

Greenhouse sends its content escaped ("&lt;p&gt;"), so old jobs hold
literal &lt;p&gt; / &#39; / &amp; in full_text and snippet.

Dry run (default, read-only):  uv run python -m scripts.clean_encoded_jd
Apply:                         uv run python -m scripts.clean_encoded_jd --apply

Uses MONGO_URI / MONGO_DB from settings, so it acts on whatever db the
current .env points at. Check that before --apply.
Ratings are left alone (they were made on the dirty text but still hold).
"""

import asyncio
import sys

import database
from config import settings
from services.jd_text import MADE_FROM_TEXT
from services.jooble_crawler import _clean_html

ENCODED = r"&(lt|gt|amp|quot|nbsp|#\d+|#x[0-9a-fA-F]+);"
FIELDS = ("full_text", "snippet")


async def main(apply: bool) -> None:
    await database.connect_to_mongo()
    db = database.get_database()
    query = {"$or": [{f: {"$regex": ENCODED}} for f in FIELDS]}

    total = await db.jobs.count_documents({})
    hits = await db.jobs.count_documents(query)
    by_source = await db.jobs.aggregate(
        [{"$match": query}, {"$group": {"_id": "$source", "n": {"$sum": 1}}}]
    ).to_list(None)
    print(f"db={settings.mongo_db} jobs={total} with_encoded_html={hits}")
    for row in sorted(by_source, key=lambda r: -r["n"]):
        print(f"  {row['_id']}: {row['n']}")

    changed = 0
    async for job in db.jobs.find(query, {f: 1 for f in FIELDS}):
        update = {}
        for f in FIELDS:
            old = job.get(f) or ""
            new = _clean_html(old)
            if f == "snippet":
                new = new[:400]
            if new != old:
                update[f] = new
        if not update:
            continue
        changed += 1
        if changed <= 3:
            old = (job.get("full_text") or "")[:120]
            print(
                f"  sample {job['_id']}:\n    before: {old!r}\n    after:  "
                f"{update.get('full_text', old)[:120]!r}"
            )
        if apply:
            await db.jobs.update_one(
                {"_id": job["_id"]}, {"$set": update, "$unset": MADE_FROM_TEXT}
            )

    print(f"{'updated' if apply else 'would update'} {changed} jobs")
    await database.close_mongo_connection()


if __name__ == "__main__":
    asyncio.run(main(apply="--apply" in sys.argv))
