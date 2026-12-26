"""Real pack cost from the usage log, compared with the estimate users are shown."""

import pytest
from datetime import datetime, timedelta, timezone

from services.pack_cost import group_packs, summarize

T0 = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)


def _row(user, secs, prompt=1000, completion=200, charged=2, absorbed=0, model="m"):
    return {
        "user_id": user,
        "at": T0 + timedelta(seconds=secs),
        "provider": "p",
        "model": model,
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "credits_charged": charged,
        "credits_absorbed": absorbed,
    }


def test_calls_close_together_are_one_pack_and_users_are_kept_apart():
    rows = [_row("a", 0), _row("a", 30), _row("a", 60), _row("b", 10), _row("a", 500)]
    packs = group_packs(rows)
    assert sorted(p["calls"] for p in packs) == [1, 1, 3]
    big = next(p for p in packs if p["calls"] == 3)
    assert (big["prompt"], big["completion"], big["charged"]) == (3000, 600, 6)


def test_uncapped_cost_adds_back_what_the_cap_absorbed():
    p = group_packs(
        [_row("a", 0, charged=5, absorbed=0), _row("a", 5, charged=7, absorbed=12)]
    )[0]
    assert (p["charged"], p["absorbed"], p["uncapped"]) == (12, 12, 24)


def _packs(uncapped_values):
    return [
        {
            "calls": 8,
            "prompt": 30000,
            "completion": 4000,
            "charged": min(v, 24),
            "absorbed": max(0, v - 24),
            "uncapped": v,
        }
        for v in uncapped_values
    ]


def test_estimate_is_judged_against_the_real_median_not_the_cap():
    s = summarize(_packs([20, 22, 24, 26, 30]), estimate=12)
    assert s["uncapped"]["median"] == 24
    assert s["estimate_vs_median"] == 0.5 and s["within_20_percent"] is False
    s = summarize(_packs([20, 22, 24, 26, 30]), estimate=22)
    assert s["within_20_percent"] is True


def test_no_packs_is_not_an_error():
    assert summarize([]) == {"packs": 0}


def test_by_step_adds_calls_and_tokens_per_step_and_old_rows_are_counted():
    from services.pack_cost import by_step

    rows = [
        {**_row("a", 0, prompt=6000), "step": "ats_critique"},
        {**_row("a", 5, prompt=6000), "step": "ats_critique"},
        {**_row("a", 9, prompt=2000, completion=900), "step": "draft"},
        _row("a", 12, prompt=1000),  # logged before the step existed
    ]
    out = by_step(rows)
    assert [s["step"] for s in out] == ["ats_critique", "draft", "(not logged)"]
    assert out[0]["calls"] == 2 and out[0]["prompt"] == 12000
    assert out[0]["share"] == 0.8  # 12000 of 15000 prompt tokens
    assert out[1]["completion"] == 900 and out[1]["credits"] == 2
    assert by_step([]) == []


@pytest.mark.anyio
async def test_the_usage_row_keeps_the_step(mongo_db):
    from bson import ObjectId

    from services import ai_usage

    uid = ObjectId()
    await mongo_db.users.insert_one({"_id": uid, "email": "s@example.com"})
    await ai_usage.record_ai_usage(
        str(uid), operation="apply_pack", provider="p", model="m",
        prompt_tokens=100, completion_tokens=10, step="claim_verify",
    )  # fmt: skip
    await ai_usage.record_ai_usage(
        str(uid), operation="rating", provider="p", model="m", prompt_tokens=5
    )
    rows = {r["operation"]: r async for r in mongo_db.ai_usage_log.find({})}
    assert rows["apply_pack"]["step"] == "claim_verify"
    assert rows["rating"]["step"] == ""
