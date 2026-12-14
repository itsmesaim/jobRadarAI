"""Provider balances. The admin records what was paid to each AI provider;
every AI call then cuts its real dollar cost from that provider's balance.

Cost uses real token counts (not the quota-weighted ones) and a per-model price
the admin sets. A model without a price costs 0 here and is listed as unpriced,
so a missing price is visible instead of looking like free usage.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from config import settings
from database import get_database

log = logging.getLogger(__name__)

DEFAULT_LOW_USD = 2.0
LOW_RUNWAY_DAYS = 3.0
RUNWAY_WINDOW_DAYS = 7


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _today() -> str:
    return _now().strftime("%Y-%m-%d")


def _provider(p: str) -> str:
    from services.llm import normalize_provider

    return normalize_provider(p) or (p or "").strip().lower()


async def price_for(provider: str, model: str) -> dict | None:
    return await get_database().ai_prices.find_one({"_id": f"{provider}|{model}"})


async def set_price(
    provider: str,
    model: str,
    *,
    input_per_m: float,
    output_per_m: float,
    embedding_per_m: float = 0.0,
    cached_input_per_m: float | None = None,
    currency: str = "USD",
    usd_rate: float | None = None,
    seller: str = "",
) -> None:
    """One writer for prices: also appends the change to the price history.
    Prices are stored in USD; a euro price list is converted with the admin's rate."""
    from services import ai_credits

    rate = _usd_rate(currency, usd_rate)
    input_per_m, output_per_m = input_per_m * rate, output_per_m * rate
    embedding_per_m *= rate
    if cached_input_per_m is not None:
        cached_input_per_m *= rate
    await ai_credits.set_model_price(
        _provider(provider),
        model,
        input_per_m=input_per_m,
        output_per_m=output_per_m,
        cached_input_per_m=cached_input_per_m,
        embedding_per_m=embedding_per_m,
    )
    await get_database().ai_prices.update_one(
        {"_id": f"{_provider(provider)}|{model}"},
        {"$set": {"seller": seller.strip()[:80]}},
    )


def _usd_rate(currency: str, usd_rate: float | None) -> float:
    """Dollars per unit of `currency`. Typed by the admin, never guessed."""
    if currency == "USD":
        return 1.0
    if currency != "EUR":
        raise ValueError("Currency must be USD or EUR.")
    if not usd_rate or not 0.5 <= usd_rate <= 2:
        raise ValueError("Enter how many dollars one euro cost you (0.5 to 2).")
    return float(usd_rate)


def _paid_totals(topups: list[dict]) -> dict:
    """Per currency: before VAT, VAT, and what left the bank."""
    totals: dict[str, dict] = {}
    for t in topups:
        row = totals.setdefault(
            t.get("currency", "USD"), {"net": 0.0, "vat": 0.0, "total": 0.0}
        )
        net = t.get("amount", t.get("amount_usd", 0.0))
        total = t.get("total_paid", net)
        row["net"] = round(row["net"] + net, 2)
        row["total"] = round(row["total"] + total, 2)
        row["vat"] = round(row["total"] - row["net"], 2)
    return totals


def _flat_cost(prompt: int, completion: int, embedding: int) -> float | None:
    rates = (
        settings.ai_cost_per_1k_prompt_tokens,
        settings.ai_cost_per_1k_completion_tokens,
        settings.ai_cost_per_1k_embedding_tokens,
    )
    if not any(r > 0 for r in rates):
        return None
    return (
        prompt / 1000 * rates[0]
        + completion / 1000 * rates[1]
        + embedding / 1000 * rates[2]
    )


async def record_spend(
    provider: str,
    model: str,
    *,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    embedding_tokens: int = 0,
    calls: int = 1,
) -> None:
    """Add one AI call to the daily ledger and cut the provider balance.
    Never raises: bookkeeping must not break the user's request."""
    try:
        provider = _provider(provider)
        db = get_database()
        price = await price_for(provider, model)
        cost, unpriced = 0.0, 0
        if price:
            cost = (
                prompt_tokens / 1e6 * price["input_per_m"]
                + completion_tokens / 1e6 * price["output_per_m"]
                + embedding_tokens / 1e6 * price.get("embedding_per_m", 0.0)
            )
        else:
            flat = _flat_cost(prompt_tokens, completion_tokens, embedding_tokens)
            if flat is None:
                unpriced = calls
            else:
                cost = flat
        day = _today()
        await db.ai_spend.update_one(
            {"_id": f"{provider}|{model}|{day}"},
            {
                "$setOnInsert": {"provider": provider, "model": model, "day": day},
                "$inc": {
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "embedding_tokens": embedding_tokens,
                    "calls": calls,
                    "cost_usd": cost,
                    "unpriced_calls": unpriced,
                },
            },
            upsert=True,
        )
        if cost:
            # no upsert: only providers the admin has topped up carry a balance
            await db.ai_balance.update_one(
                {"_id": provider}, {"$inc": {"spent_usd": cost}}
            )
    except Exception:
        log.warning("ai spend bookkeeping failed", exc_info=True)


async def add_topup(
    provider: str,
    amount: float,
    note: str = "",
    *,
    currency: str = "USD",
    usd_rate: float | None = None,
    vat_pct: float = 0.0,
    seller: str = "",
) -> None:
    """`amount` is before VAT, in `currency`. Only that becomes AI balance."""
    if not (0 < amount <= 1_000_000):
        raise ValueError("Amount must be more than 0.")
    if not 0 <= vat_pct <= 50:
        raise ValueError("VAT must be between 0 and 50 percent.")
    amount_usd = round(float(amount) * _usd_rate(currency, usd_rate), 4)
    await get_database().ai_balance.update_one(
        {"_id": _provider(provider)},
        {
            "$inc": {"paid_usd": amount_usd},
            "$setOnInsert": {"spent_usd": 0.0, "low_usd": DEFAULT_LOW_USD},
            "$push": {
                "topups": {
                    "amount_usd": amount_usd,
                    "amount": float(amount),
                    "currency": currency,
                    "vat_pct": float(vat_pct),
                    "total_paid": round(amount * (1 + vat_pct / 100), 2),
                    "seller": seller.strip()[:80],
                    "note": note[:200],
                    "at": _now(),
                }
            },
        },
        upsert=True,
    )


async def set_threshold(provider: str, low_usd: float) -> None:
    if low_usd < 0:
        raise ValueError("Threshold cannot be negative.")
    await get_database().ai_balance.update_one(
        {"_id": _provider(provider)},
        {"$set": {"low_usd": float(low_usd)}},
        upsert=False,
    )


async def overview() -> dict:
    db = get_database()
    cutoff = (_now() - timedelta(days=RUNWAY_WINDOW_DAYS - 1)).strftime("%Y-%m-%d")
    month = _now().strftime("%Y-%m")
    balances = {b["_id"]: b async for b in db.ai_balance.find({})}
    week_cost: dict[str, float] = {}
    month_cost: dict[str, float] = {}
    used_models: dict[str, set] = {}
    async for d in db.ai_spend.find(
        {"day": {"$gte": (_now() - timedelta(days=31)).strftime("%Y-%m-%d")}}
    ):
        p = d["provider"]
        used_models.setdefault(p, set()).add(d["model"])
        if d["day"] >= cutoff:
            week_cost[p] = week_cost.get(p, 0.0) + d.get("cost_usd", 0.0)
        if d["day"].startswith(month):
            month_cost[p] = month_cost.get(p, 0.0) + d.get("cost_usd", 0.0)
    prices = {x["_id"] async for x in db.ai_prices.find({}, {"_id": 1})}

    rows = []
    for p in sorted(set(balances) | set(used_models)):
        b = balances.get(p)
        flat = _flat_cost(1, 1, 1) is not None
        unpriced = sorted(
            m for m in used_models.get(p, ()) if f"{p}|{m}" not in prices and not flat
        )
        per_day = week_cost.get(p, 0.0) / RUNWAY_WINDOW_DAYS
        row = {
            "provider": p,
            "paid_usd": None,
            "spent_usd": None,
            "remaining_usd": None,
            "low_usd": None,
            "topups": [],
            "paid_totals": {},
            "week_cost_usd": round(week_cost.get(p, 0.0), 4),
            "month_cost_usd": round(month_cost.get(p, 0.0), 4),
            "per_day_usd": round(per_day, 4),
            "runway_days": None,
            "unpriced_models": unpriced,
            "status": "untracked",
        }
        if b:
            remaining = b.get("paid_usd", 0.0) - b.get("spent_usd", 0.0)
            low = b.get("low_usd", DEFAULT_LOW_USD)
            runway = remaining / per_day if per_day > 0 and remaining > 0 else None
            if remaining <= 0:
                status = "empty"
            elif remaining <= low or (runway is not None and runway < LOW_RUNWAY_DAYS):
                status = "low"
            else:
                status = "ok"
            row.update(
                paid_usd=round(b.get("paid_usd", 0.0), 4),
                spent_usd=round(b.get("spent_usd", 0.0), 6),
                remaining_usd=round(remaining, 4),
                low_usd=low,
                topups=b.get("topups", [])[-10:],
                paid_totals=_paid_totals(b.get("topups", [])),
                runway_days=runway,
                status=status,
            )
        rows.append(row)
    return {"providers": rows}


def send_billing_alert_email(
    *, provider: str, remaining_usd: float, status: str
) -> None:
    from services.email import send_billing_alert_admin_email

    send_billing_alert_admin_email(
        to_email=(settings.admin_email or "").strip(),
        provider=provider,
        remaining_usd=remaining_usd,
        status=status,
    )


async def check_low_balances() -> None:
    """Email the admin when a provider is low or empty: once per provider per day."""
    import asyncio

    from pymongo.errors import DuplicateKeyError

    if not (settings.admin_email or "").strip():
        return
    db = get_database()
    for row in (await overview())["providers"]:
        if row["status"] not in ("low", "empty"):
            continue
        try:
            await db.billing_alerts.insert_one({"_id": f"{row['provider']}:{_today()}"})
        except DuplicateKeyError:
            continue
        except Exception:
            log.warning("billing alert bookkeeping failed", exc_info=True)
            continue
        try:
            await asyncio.to_thread(
                send_billing_alert_email,
                provider=row["provider"],
                remaining_usd=row["remaining_usd"],
                status=row["status"],
            )
        except Exception as exc:
            log.warning("billing alert email failed: %s", type(exc).__name__)


async def migrate_low_line_to_two() -> None:
    """One time: providers recorded before the default dropped from $5 to $2 move to $2.
    A marker keeps later edits in Admin from being overwritten on the next start."""
    db = get_database()
    marker = {"_id": "low_line_2usd"}
    if await db.ai_settings.find_one(marker):
        return
    await db.ai_balance.update_many({}, {"$set": {"low_usd": DEFAULT_LOW_USD}})
    await db.ai_settings.insert_one({**marker, "at": _now()})
