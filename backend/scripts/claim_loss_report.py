"""Why did keyword coverage fall at the claim check? Read only: it never writes.

    cd backend
    uv run python scripts/claim_loss_report.py            # the most recent pack
    uv run python scripts/claim_loss_report.py --job-id <id> --user-id <id>

For the pack it shows the coverage trace, then each claim the claim check rewrote or dropped:
the original text, what replaced it, why, and which job terms went with it. Last, the terms
lost, split into ones your master CV supports (the claim check could have kept them) and real
gaps. It prints the pack owner's own CV and letter lines, so run it only for your own checks.
"""

import argparse
import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from bson import ObjectId  # noqa: E402

from database import connect_to_mongo, get_database  # noqa: E402
from services import apply_pack as ap  # noqa: E402
from services import keyword_coverage as kc  # noqa: E402
from services.claim_loss import lost_terms  # noqa: E402


async def latest(db, job_id, user_id):
    query = {"apply_pack_cache": {"$exists": True}}
    if job_id:
        query["_id"] = ObjectId(job_id)
    best = None
    async for job in db.jobs.find(query):
        for uid, cache in (job.get("apply_pack_cache") or {}).items():
            if user_id and uid != user_id:
                continue
            at = cache.get("generated_at")
            if at and (best is None or at > best[0]):
                best = (at, job, uid, cache)
    return best


def cut(text, n=220):
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1] + "..."


async def main(job_id, user_id):
    await connect_to_mongo()
    db = get_database()
    found = await latest(db, job_id, user_id)
    if not found:
        print("no pack found")
        return
    at, job, uid, cache = found
    user = await db.users.find_one({"_id": ObjectId(uid)}) or {}
    ats, content = cache.get("ats") or {}, cache.get("content") or {}
    print(f"pack generated {at:%Y-%m-%d %H:%M} UTC  job: {cut(job.get('title'), 60)}")
    print("coverage trace:")
    for t in (ats.get("coverage") or {}).get("trace") or [
        "(none: made before the trace)"
    ]:
        print(
            f"  {t}"
            if isinstance(t, str)
            else f"  {t['stage']:22} {t['pct']}%  (CV {t['cv']}%, letter {t['letter']}%)"
        )
    rejected = (ats.get("claim_check") or {}).get("rejected") or []
    terms = list(ats.get("matched") or []) + list(ats.get("missing") or [])
    pack = ap.ApplyPackContent(**content)
    res = lost_terms(
        rejected,
        terms,
        cv_text=kc.cv_text_of(pack),
        letter_text=kc.letter_text_of(pack),
        master_text=ap._format_master_cv(user, job),
    )
    print(
        f"\n{len(rejected)} claims changed by the claim check, {len(terms)} job terms"
    )
    for r in res["rows"]:
        print(f"\n[{r['where']}] {r['outcome']}: {'; '.join(r.get('reasons') or [])}")
        print(f"  was : {cut(r.get('claim'))}")
        print(f"  now : {cut(r.get('replacement')) or '(removed)'}")
        if r["lost"]:
            print(f"  terms lost here: {', '.join(r['lost'])}")
    print("\nterms lost at the claim check:")
    for x in res["lost"]:
        print(
            f"  {x['term']:24} master CV has it: {x['in_master_cv']!s:5}  {x['outcome']}: {cut(x['reason'], 90)}"
        )
    print(f"\nrecoverable (CV backs them): {res['recoverable']}")
    print(f"real gaps (CV does not):      {res['real_gaps']}")


if __name__ == "__main__":
    ap_ = argparse.ArgumentParser()
    ap_.add_argument("--job-id")
    ap_.add_argument("--user-id")
    a = ap_.parse_args()
    asyncio.run(main(a.job_id, a.user_id))
