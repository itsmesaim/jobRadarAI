"""How much does one apply pack really cost? Read only: it never writes to the database.

    cd backend
    uv run python scripts/pack_cost_report.py --days 30

For each model: how many packs, model calls per pack, tokens, credits charged (after the 2x cap)
and credits it would have cost without the cap, next to the estimate users are shown. Prints
totals only: no user ids, no emails, no CV text. Suggested SEEDS values are printed for you to
review; nothing is changed.
"""

import argparse
import asyncio
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from database import connect_to_mongo, get_database  # noqa: E402
from services import ai_credits  # noqa: E402
from services.pack_cost import by_step, group_packs, summarize  # noqa: E402


async def main(days: int) -> None:
    await connect_to_mongo()
    since = datetime.now(timezone.utc) - timedelta(days=days)
    rows = (
        await get_database()
        .ai_usage_log.find(
            {
                "operation": "apply_pack",
                "at": {"$gte": since},
                "refunded_at": {"$exists": False},
            },
            {
                "user_id": 1, "at": 1, "provider": 1, "model": 1, "step": 1,
                "prompt_tokens": 1, "completion_tokens": 1,
                "credits_charged": 1, "credits_absorbed": 1,
            },
        )
        .to_list(200000)
    )  # fmt: skip
    packs = group_packs(rows)
    by_model: dict[tuple, list[dict]] = {}
    for p in packs:
        by_model.setdefault((p["provider"], p["model"]), []).append(p)
    print(f"{len(rows)} model calls, {len(packs)} packs, last {days} days")
    for (provider, model), group in sorted(
        by_model.items(), key=lambda kv: -len(kv[1])
    ):
        est = await ai_credits.estimate_credits("pack", provider, model)
        s = summarize(group, est["credits"] if est else None)
        print(f"\n{provider}/{model}: {s['packs']} packs")
        for key in ("calls", "prompt", "completion", "charged", "uncapped"):
            print(
                f"  {key:11} p10 {s[key]['p10']:>8} median {s[key]['median']:>8} p90 {s[key]['p90']:>8}"
            )
        print(f"  capped share {s['capped_share']}")
        if est:
            print(
                f"  shown estimate {s['estimate']} credits, cap {est['cap']}; "
                f"estimate / real median {s['estimate_vs_median']}; within 20%: {s['within_20_percent']}; "
                f"charged median / estimate {s['charged_vs_estimate']}"
            )
        print(
            f'  suggested SEEDS["pack"]: {{"calls": {round(s["calls"]["median"])}, '
            f'"prompt": {round(s["prompt"]["median"])}, "completion": {round(s["completion"]["median"])}}}'
        )
    print("\nper step (all models; calls, tokens and credits without the cap):")
    for r in by_step(rows):
        print(
            f"  {r['step']:22} calls {r['calls']:>4}  prompt {r['prompt']:>9} ({r['share']:.0%})"
            f"  completion {r['completion']:>8}  credits {r['credits']:>5}"
        )
    print(f'\ncurrent SEEDS["pack"]: {ai_credits.SEEDS["pack"]}')


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30)
    asyncio.run(main(ap.parse_args().days))
