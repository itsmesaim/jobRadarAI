"""What one apply pack really costs, from the usage log. Read only.

The pack estimate shown to users comes from fixed token counts (ai_credits.SEEDS["pack"]),
measured on 2026-12-09 with 4 model calls per pack. Packs now make more calls (keyword
extraction, claim check, ranking were added on 2026-12-14). This module turns the real rows
of `ai_usage_log` into one record per pack and compares them with the estimate, so the
numbers can be changed on evidence. It never writes.

Usage rows do not carry a pack id, so calls by one user are grouped into a pack while the gap
between two calls stays under GAP_SECONDS.
"""

from __future__ import annotations

from statistics import median

GAP_SECONDS = 90


def group_packs(rows: list[dict]) -> list[dict]:
    """One dict per pack: user-free totals. `rows` are ai_usage_log rows, any order."""
    by_user: dict[str, list[dict]] = {}
    for r in rows:
        by_user.setdefault(str(r.get("user_id")), []).append(r)
    packs = []
    for calls in by_user.values():
        calls.sort(key=lambda r: r["at"])
        current: list[dict] = []
        for r in calls:
            if current and (r["at"] - current[-1]["at"]).total_seconds() > GAP_SECONDS:
                packs.append(_pack(current))
                current = []
            current.append(r)
        if current:
            packs.append(_pack(current))
    return packs


def _pack(calls: list[dict]) -> dict:
    charged = sum(c.get("credits_charged", 0) for c in calls)
    absorbed = sum(c.get("credits_absorbed", 0) for c in calls)
    return {
        "provider": calls[0].get("provider"),
        "model": calls[0].get("model"),
        "calls": len(calls),
        "prompt": sum(c.get("prompt_tokens", 0) for c in calls),
        "completion": sum(c.get("completion_tokens", 0) for c in calls),
        "charged": charged,
        "absorbed": absorbed,
        "uncapped": charged + absorbed,  # what it would have cost without the 2x cap
    }


def _spread(values: list[float]) -> dict:
    v = sorted(values)
    pick = lambda q: v[min(len(v) - 1, int(q * len(v)))]  # noqa: E731
    return {"p10": pick(0.1), "median": median(v), "p90": pick(0.9)}


def summarize(packs: list[dict], estimate: int | None = None) -> dict:
    """Medians and spread for one model's packs, and how far `estimate` (credits) is from them."""
    if not packs:
        return {"packs": 0}
    out = {
        "packs": len(packs),
        "calls": _spread([p["calls"] for p in packs]),
        "prompt": _spread([p["prompt"] for p in packs]),
        "completion": _spread([p["completion"] for p in packs]),
        "charged": _spread([p["charged"] for p in packs]),
        "uncapped": _spread([p["uncapped"] for p in packs]),
        "capped_share": round(sum(1 for p in packs if p["absorbed"]) / len(packs), 2),
    }
    if estimate:
        real = out["uncapped"]["median"]
        out["estimate"] = estimate
        out["estimate_vs_median"] = round(estimate / real, 2) if real else None
        out["within_20_percent"] = bool(real) and abs(estimate - real) / real <= 0.2
        out["charged_vs_estimate"] = round(out["charged"]["median"] / estimate, 2)
    return out


def by_step(rows: list[dict]) -> list[dict]:
    """Calls and tokens per pack step, biggest prompt share first. Rows written before the
    step was logged count under "(not logged)". `share` is the step's part of all prompt tokens.
    """
    steps: dict[str, dict] = {}
    for r in rows:
        s = steps.setdefault(
            r.get("step") or "(not logged)",
            {
                "step": r.get("step") or "(not logged)",
                "calls": 0,
                "prompt": 0,
                "completion": 0,
                "credits": 0,
            },
        )
        s["calls"] += 1
        s["prompt"] += r.get("prompt_tokens", 0)
        s["completion"] += r.get("completion_tokens", 0)
        s["credits"] += r.get("credits_charged", 0) + r.get("credits_absorbed", 0)
    total = sum(s["prompt"] for s in steps.values())
    for s in steps.values():
        s["share"] = round(s["prompt"] / total, 2) if total else 0
    return sorted(steps.values(), key=lambda s: -s["prompt"])
