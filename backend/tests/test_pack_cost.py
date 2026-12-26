"""Real pack cost from the usage log, compared with the estimate users are shown."""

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
