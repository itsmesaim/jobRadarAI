"""How much stored data the Batch 3 bugs touched. Read-only, prints counts only.

Run:  uv run python -m scripts.batch3_dry_run
Uses MONGO_URI / MONGO_DB from settings, so it reads whatever db the current .env points at.
"""

import asyncio
from collections import Counter

import database
from services.jd_text import is_cut_off

ENTITY = r"&(lt|gt|amp|quot|nbsp|rsquo|#\d+|#x[0-9a-fA-F]+);"


def _name(value) -> str:
    return " ".join(str(value or "").lower().split())


async def counts(db) -> dict[str, int]:
    out = Counter()

    # #4: packs saved for someone with two jobs at one employer.
    async for user in db.users.find({}, {"cv.structured.experience": 1}):
        jobs = ((user.get("cv") or {}).get("structured") or {}).get("experience") or []
        twice = {
            c: n
            for c, n in Counter(_name(e.get("company")) for e in jobs).items()
            if c and n > 1
        }
        if not twice:
            continue
        out["#4 users with two jobs at one company"] += 1
        key = f"apply_pack_cache.{user['_id']}.content"
        async for job in db.jobs.find({key: {"$exists": True}}, {key: 1}):
            content = job["apply_pack_cache"][str(user["_id"])]["content"] or {}
            out["#4 saved packs of those users"] += 1
            have = Counter(
                _name(r.get("company"))
                for r in content.get("tailored_experience") or []
            )
            if any(have[c] < n for c, n in twice.items()):
                out["#4 of them missing a job (rebuild the pack)"] += 1

    # #10: what Lever jobs lost cannot be seen in the stored text.
    out["#10 stored Lever jobs (sections may be missing)"] = (
        await db.jobs.count_documents({"source": "lever"})
    )

    # #53
    gh = {"source": "greenhouse"}
    out["#53 Greenhouse jobs"] = await db.jobs.count_documents(gh)
    out["#53 of them with leftover &...; codes"] = await db.jobs.count_documents(
        {**gh, "full_text": {"$regex": ENTITY}}
    )
    out["#53 of them with no line breaks"] = await db.jobs.count_documents(
        {**gh, "full_text": {"$not": {"$regex": "\n"}}}
    )

    # #76: scores already given to a cut-off preview.
    async for job in db.jobs.find(
        {"ratings": {"$exists": True}}, {"ratings": 1, "full_text": 1, "snippet": 1}
    ):
        if not is_cut_off(job.get("full_text") or job.get("snippet") or ""):
            continue
        scored = sum(
            isinstance((r or {}).get("score"), int) and r["score"] > 0
            for r in (job.get("ratings") or {}).values()
        )
        out["#76 scores given to cut-off text"] += scored

    return dict(out)


async def main() -> None:
    await database.connect_to_mongo()
    try:
        for name, n in (await counts(database.get_database())).items():
            print(f"{name}: {n}")
    finally:
        await database.close_mongo_connection()


if __name__ == "__main__":
    asyncio.run(main())
