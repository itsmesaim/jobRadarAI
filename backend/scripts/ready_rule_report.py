"""Who would stop being "ready" if the Ready rule changes? Read only: it never writes.

    cd backend
    uv run python scripts/ready_rule_report.py

Counts users who pass today's rule (CV, role, an active country, level, nationality and a
visa status) but would fail the new one (every active country answers the sponsorship
question; Remote is exempt). Prints counts, the unanswered countries and user ids only,
never emails.
"""

import asyncio
import os
import sys
from collections import Counter

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from database import connect_to_mongo, get_database  # noqa: E402
from services.countries import canonical_country  # noqa: E402
from services.markets import markets_of  # noqa: E402
from services.readiness import gaps_new, gaps_old, newly_not_ready  # noqa: E402

FIELDS = {
    "cv": 1,
    "primary_role": 1,
    "markets": 1,
    "preferred_locations": 1,
    "visa_country": 1,
    "can_work_without_sponsorship": 1,
    "visa_type": 1,
    "visa_status": 1,
    "experience_level": 1,
    "nationality": 1,
}


def summarize(users: list[dict]) -> dict:
    total = len(users)
    ready_old = [u for u in users if not gaps_old(u)]
    ready_new = [u for u in users if not gaps_new(u)]
    hit = [(u, newly_not_ready(u)) for u in ready_old]
    hit = [(u, why) for u, why in hit if why]
    reasons = Counter(r.split(":")[0] for _, why in hit for r in why)
    bad = [
        (str(u["_id"]), m["country"])
        for u in users
        for m in markets_of(u)
        if not canonical_country(m.get("country", ""))
    ]
    return {
        "invalid_countries": sorted(set(bad)),
        "users": total,
        "ready_now": len(ready_old),
        "ready_after": len(ready_new),
        "newly_not_ready": len(hit),
        "reasons": dict(reasons),
        "ids": [str(u["_id"]) for u, _ in hit],
        "countries_unanswered": Counter(
            r.split(":", 1)[1] for _, why in hit for r in why if ":" in r
        ).most_common(10),
    }


async def main() -> None:
    await connect_to_mongo()
    db = get_database()
    users = [u async for u in db.users.find({}, FIELDS)]
    out = summarize(users)
    print(f"Users: {out['users']}")
    print(f"Ready under today's rule: {out['ready_now']}")
    print(f"Ready under the new rule: {out['ready_after']}")
    print(f"Would become not ready: {out['newly_not_ready']}")
    for k, v in out["reasons"].items():
        print(f"  reason {k}: {v}")
    print(f"  countries they have not answered: {out['countries_unanswered']}")
    for uid in out["ids"][:50]:
        print(f"  user {uid}")
    print(f"Saved countries that are not on the list: {len(out['invalid_countries'])}")
    for uid, name in out["invalid_countries"]:
        print(f"  user {uid}: {name!r}")


if __name__ == "__main__":
    asyncio.run(main())
