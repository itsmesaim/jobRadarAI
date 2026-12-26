"""Real-cost credits: what one model call costs in USD, and how many credits that is.

    cost_usd = prompt/1e6 x input_price + cached/1e6 x cached_price + completion/1e6 x output_price
    credits  = max(1, ceil(cost_usd x (1 + margin) / credit_value_usd))      (per model call)

Prices live in `ai_prices` (current) and `ai_price_history` (every change, with its effective
date). Every usage row stores the price it was charged at, so a later price change never alters
an old record and a refund returns exactly what was charged. A model with no price is charged at
a conservative fallback rate and flagged, never treated as free.
"""

from __future__ import annotations

import logging
import math
from contextvars import ContextVar
from datetime import datetime, timezone

from config import settings
from database import get_database

SETTINGS_ID = "credits"


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ── admin-set margin and credit value ───────────────────────────────────────
async def get_credit_settings() -> dict:
    doc = await get_database().ai_settings.find_one({"_id": SETTINGS_ID}) or {}
    return {
        "margin_pct": float(doc.get("margin_pct", settings.credit_margin_pct)),
        "credit_value_usd": float(
            doc.get("credit_value_usd", settings.credit_value_usd)
        ),
    }


async def set_credit_settings(margin_pct: float, credit_value_usd: float) -> dict:
    if not (0 <= margin_pct <= 1000):
        raise ValueError("Margin must be between 0 and 1000 percent.")
    if not (0 < credit_value_usd <= 10):
        raise ValueError("Credit value must be more than 0 and at most 10 USD.")
    await get_database().ai_settings.update_one(
        {"_id": SETTINGS_ID},
        {
            "$set": {
                "margin_pct": float(margin_pct),
                "credit_value_usd": float(credit_value_usd),
                "updated_at": _now(),
            }
        },
        upsert=True,
    )
    return await get_credit_settings()


log = logging.getLogger(__name__)
_warned_free_env = False


async def get_free_tier() -> dict:
    """Free allowance per new user. The Admin value wins. If Admin has none yet, the code default
    (100 a day, 1000 a month) is stored as the Admin value, so it can be edited and is never replaced
    by .env. Old FREE_*_TOKEN_LIMIT lines in .env are ignored, with one warning."""
    global _warned_free_env
    from config import env_free_tier_override_present

    if not _warned_free_env and env_free_tier_override_present():
        _warned_free_env = True
        log.warning(
            "FREE_DAILY_TOKEN_LIMIT / FREE_MONTHLY_TOKEN_LIMIT in the environment are ignored. "
            "Set the free tier in the Admin panel (AI billing, Credit pricing)."
        )
    db = get_database()
    doc = await db.ai_settings.find_one({"_id": SETTINGS_ID}) or {}
    unit = max(1, settings.credit_tokens)
    missing = {}
    if doc.get("free_daily_credits") is None:
        missing["free_daily_credits"] = settings.free_daily_token_limit // unit
    if doc.get("free_monthly_credits") is None:
        missing["free_monthly_credits"] = settings.free_monthly_token_limit // unit
    if missing:
        await db.ai_settings.update_one(
            {"_id": SETTINGS_ID}, {"$set": missing}, upsert=True
        )
        doc = {**doc, **missing}
    daily = doc.get("free_daily_credits")
    monthly = doc.get("free_monthly_credits")
    return {
        "daily_credits": (
            daily if daily is not None else settings.free_daily_token_limit // unit
        ),
        "monthly_credits": (
            monthly
            if monthly is not None
            else settings.free_monthly_token_limit // unit
        ),
        "daily_units": (
            daily * unit if daily is not None else settings.free_daily_token_limit
        ),
        "monthly_units": (
            monthly * unit if monthly is not None else settings.free_monthly_token_limit
        ),
    }


async def set_free_tier(daily_credits: int, monthly_credits: int) -> dict:
    if not (0 <= daily_credits <= 1_000_000 and 0 <= monthly_credits <= 10_000_000):
        raise ValueError(
            "Free credits must be between 0 and the allowed maximum (0 means unlimited)."
        )
    if monthly_credits and daily_credits and monthly_credits < daily_credits:
        raise ValueError("The monthly amount cannot be smaller than the daily amount.")
    await get_database().ai_settings.update_one(
        {"_id": SETTINGS_ID},
        {
            "$set": {
                "free_daily_credits": int(daily_credits),
                "free_monthly_credits": int(monthly_credits),
            }
        },
        upsert=True,
    )
    return await get_free_tier()


# ── prices and their history ────────────────────────────────────────────────
def _key(provider: str, model: str) -> str:
    return f"{provider}|{model}"


async def get_price(provider: str, model: str) -> dict | None:
    return await get_database().ai_prices.find_one({"_id": _key(provider, model)})


async def set_model_price(
    provider: str,
    model: str,
    *,
    input_per_m: float,
    output_per_m: float,
    cached_input_per_m: float | None = None,
    embedding_per_m: float = 0.0,
    effective_from: datetime | None = None,
    source: str = "admin",
) -> dict:
    """Set the current price and append it to the history. Old usage rows keep their own snapshot."""
    vals = [input_per_m, output_per_m, embedding_per_m] + (
        [cached_input_per_m] if cached_input_per_m is not None else []
    )
    if min(vals) < 0:
        raise ValueError("Prices cannot be negative.")
    db = get_database()
    when = effective_from or _now()
    doc = {
        "_id": _key(provider, model),
        "provider": provider,
        "model": model,
        "input_per_m": float(input_per_m),
        "output_per_m": float(output_per_m),
        "cached_input_per_m": (
            None if cached_input_per_m is None else float(cached_input_per_m)
        ),
        "embedding_per_m": float(embedding_per_m),
        "effective_from": when,
    }
    await db.ai_prices.replace_one({"_id": doc["_id"]}, doc, upsert=True)
    await db.ai_price_history.insert_one(
        {k: v for k, v in doc.items() if k != "_id"}
        | {"source": source, "recorded_at": _now()}
    )
    return doc


async def price_history(provider: str, model: str) -> list[dict]:
    rows = (
        await get_database()
        .ai_price_history.find({"provider": provider, "model": model})
        .sort("recorded_at", -1)
        .to_list(100)
    )
    return [{k: v for k, v in r.items() if k != "_id"} for r in rows]


_WARNED_UNPRICED: set[tuple[str, str]] = set()  # one warning per model per process


async def price_snapshot(provider: str, model: str) -> dict:
    """The price a call is charged at, frozen into its usage row. `priced` False = fallback rate."""
    p = await get_price(provider, model)
    if p:
        return {
            "input_per_m": p["input_per_m"],
            "output_per_m": p["output_per_m"],
            "cached_input_per_m": p.get("cached_input_per_m"),
            "embedding_per_m": p.get("embedding_per_m", 0.0),
            "priced": True,
            "effective_from": p.get("effective_from"),
        }
    if (provider, model) not in _WARNED_UNPRICED:
        _WARNED_UNPRICED.add((provider, model))
        log.warning(
            "model %s/%s has no price row: charging the default rate. Set its price in Admin.",
            provider,
            model,
        )
    return {
        "input_per_m": settings.unpriced_input_per_m,
        "output_per_m": settings.unpriced_output_per_m,
        "cached_input_per_m": None,
        "embedding_per_m": 0.0,
        "priced": False,
        "effective_from": None,
    }


# ── the formula ─────────────────────────────────────────────────────────────
def cost_usd(
    snap: dict,
    prompt: int = 0,
    completion: int = 0,
    cached: int = 0,
    embedding: int = 0,
) -> float:
    cached = min(max(cached, 0), prompt)
    cached_price = (
        snap["cached_input_per_m"]
        if snap.get("cached_input_per_m") is not None
        else snap["input_per_m"]
    )
    return (
        (prompt - cached) / 1e6 * snap["input_per_m"]
        + cached / 1e6 * cached_price
        + completion / 1e6 * snap["output_per_m"]
        + embedding / 1e6 * snap.get("embedding_per_m", 0.0)
    )


def credits_for(
    cost: float, margin_pct: float, credit_value_usd: float, minimum: int = 1
) -> int:
    raw = cost * (1 + margin_pct / 100.0) / credit_value_usd
    return max(minimum, math.ceil(round(raw, 9)))


# ── a cap on what one job (an apply pack) may charge ────────────────────────
_CAP: ContextVar[dict | None] = ContextVar("ai_credit_cap", default=None)


def start_cap(limit_credits: int) -> dict:
    """Charge at most `limit_credits` inside this task; the rest is absorbed and logged."""
    cap = {"limit": int(limit_credits), "charged": 0, "absorbed": 0}
    _CAP.set(cap)
    return cap


def apply_cap(credits: int) -> tuple[int, int]:
    """(credits to charge, credits absorbed) after the per-job cap."""
    cap = _CAP.get()
    if cap is None:
        return credits, 0
    room = max(0, cap["limit"] - cap["charged"])
    charge = min(credits, room)
    cap["charged"] += charge
    cap["absorbed"] += credits - charge
    return charge, credits - charge


# ── estimates ───────────────────────────────────────────────────────────────
# Measured means per operation (totals per pack / rating / chat answer), averaged over the three
# tiers gpt-5.4-nano, gpt-5.4-mini and gpt-5.4, 2 runs each. Source: eval_results/cross_model_2026-12-09.json,
# made with scripts/cross_model_eval.py. Token counts barely differ between models (pack input 14.8k to
# 15.7k), so one set serves every model; the price does the rest. Re-run the script to refresh.
SEEDS: dict[str, dict] = {
    "pack": {"calls": 4, "prompt": 15153, "completion": 2318},
    "rating": {"calls": 1, "prompt": 4053, "completion": 418},
    "chat": {"calls": 1, "prompt": 2441, "completion": 324},
}
# The fact check that follows a chat reply on models big enough to judge it (see is_small_model).
# Measured 2026-12-26 on DeepSeek flash with scripts evals/chat_eval.py: prompt 2044, completion 61.
CHAT_CHECK_SEED = {"prompt": 2044, "completion": 61}


async def estimate_credits(
    operation: str, provider: str | None, model: str | None
) -> dict | None:
    """{"credits", "low", "high", "priced"} for one pack / rating / chat answer on this model."""
    seed = SEEDS.get(operation)
    if not seed or not model:
        return None
    snap = await price_snapshot(provider or "", model)
    cs = await get_credit_settings()
    n = max(1, round(seed["calls"]))
    per_call = credits_for(
        cost_usd(snap, int(seed["prompt"] / n), int(seed["completion"] / n)),
        cs["margin_pct"],
        cs["credit_value_usd"],
    )
    est = per_call * n
    from services.ai_models import is_small_model  # here: ai_models imports this module

    if operation == "chat" and not is_small_model(model):
        # one more call, and every call costs at least one credit
        est += credits_for(
            cost_usd(snap, CHAT_CHECK_SEED["prompt"], CHAT_CHECK_SEED["completion"]),
            cs["margin_pct"],
            cs["credit_value_usd"],
        )
    cap = est * settings.credit_cap_multiple
    if operation == "pack":
        # A real pack makes about 12 calls, not the 4 the seed assumes, so it nearly always
        # reaches the cap (production, Dec 2026: estimate 12, charged 24). The number shown is
        # what is actually charged: the cap. The cap itself is unchanged.
        est = cap
    return {"credits": est, "cap": cap, "priced": snap["priced"]}


async def credit_report(days: int) -> dict:
    """Per model over the last `days`: real cost vs credits charged valued in USD, net of refunds."""
    from datetime import timedelta

    since = _now() - timedelta(days=days)
    pipe = [
        {"$match": {"at": {"$gte": since}, "refunded_at": {"$exists": False}}},
        {
            "$group": {
                "_id": {"provider": "$provider", "model": "$model"},
                "calls": {"$sum": 1},
                "prompt_tokens": {"$sum": "$prompt_tokens"},
                "completion_tokens": {"$sum": "$completion_tokens"},
                "cost_usd": {"$sum": "$cost_usd"},
                "credits": {"$sum": "$credits_charged"},
                "value_usd": {"$sum": "$credits_value_usd"},
                "absorbed": {"$sum": "$credits_absorbed"},
                "unpriced_calls": {
                    "$sum": {"$cond": [{"$eq": ["$price.priced", False]}, 1, 0]}
                },
            }
        },
    ]
    rows = []
    async for r in get_database().ai_usage_log.aggregate(pipe):
        cost, value = r["cost_usd"], r["value_usd"]
        rows.append(
            {
                "provider": r["_id"]["provider"],
                "model": r["_id"]["model"],
                "calls": r["calls"],
                "prompt_tokens": r["prompt_tokens"],
                "completion_tokens": r["completion_tokens"],
                "cost_usd": round(cost, 6),
                "credits_charged": r["credits"],
                "credits_value_usd": round(value, 6),
                "credits_absorbed": r["absorbed"],
                "net_usd": round(value - cost, 6),
                "unpriced_calls": r["unpriced_calls"],
                "below_cost": value < cost,
            }
        )
    rows.sort(key=lambda x: -x["cost_usd"])
    return {
        "days": days,
        "models": rows,
        "total_cost_usd": round(sum(x["cost_usd"] for x in rows), 6),
        "total_value_usd": round(sum(x["credits_value_usd"] for x in rows), 6),
        "below_cost_models": [
            f"{x['provider']}/{x['model']}" for x in rows if x["below_cost"]
        ],
    }
