"""What customers paid us, what they used, and what is left after the AI bill.

The admin records a payment when granting credits (amount in USD, credits given). Every figure here
is computed from those rows and from `ai_usage_log`, so nothing is stored twice:
  paid        = sum of recorded payments
  used        = credits taken from the user's bought credits (`credits_topup.used`)
  AI cost     = real provider cost of the calls (`ai_usage_log.cost_usd`, refunded calls left out)
  left        = paid - AI cost
"""

from __future__ import annotations

from datetime import datetime, timezone

from bson import ObjectId
from pymongo.errors import DuplicateKeyError

from config import settings
from database import get_database


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(d: datetime) -> datetime:
    """Mongo hands back naive UTC datetimes unless the client is tz-aware."""
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


async def record_payment(
    user_id: str,
    paid_usd: float,
    credits: int,
    note: str,
    admin_email: str,
    key: str = "",
) -> bool:
    """False when the payment of this `key` was recorded before: nothing is written."""
    if not (0 < paid_usd <= 1_000_000):
        raise ValueError("Amount paid must be more than 0 and at most 1,000,000.")
    user = await get_database().users.find_one(
        {"_id": ObjectId(user_id)}, {"email": 1, "name": 1}
    )
    row = {
        "user_id": user_id,
        "email": (user or {}).get("email", ""),
        "name": (user or {}).get("name", ""),
        "paid_usd": round(float(paid_usd), 2),
        "credits": int(credits),
        "note": (note or "")[:200],
        "recorded_by": admin_email,
        "at": _now(),
    }
    if key:
        row["_id"] = key
    try:
        await get_database().customer_payments.insert_one(row)
    except DuplicateKeyError:
        return False
    return True


async def _ai_cost(match: dict) -> dict[str, float]:
    """Real AI cost per user id (key "") summed over `match`, refunded calls left out."""
    rows = get_database().ai_usage_log.aggregate(
        [
            {"$match": {**match, "refunded_at": {"$exists": False}}},
            {"$group": {"_id": "$user_id", "cost": {"$sum": "$cost_usd"}}},
        ]
    )
    return {r["_id"]: float(r["cost"] or 0) async for r in rows}


async def report() -> dict:
    db = get_database()
    payments = [p async for p in db.customer_payments.find({}).sort("at", -1)]
    month_start = _now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    cost_all = await _ai_cost({})
    cost_month = await _ai_cost({"at": {"$gte": month_start}})

    by_user: dict[str, dict] = {}
    for p in payments:
        row = by_user.setdefault(
            p["user_id"],
            {
                "user_id": p["user_id"],
                "email": p.get("email", ""),
                "name": p.get("name", ""),
                "paid_usd": 0.0,
                "credits_bought": 0,
                "payments": 0,
                "last_paid_at": p["at"],
            },
        )
        row["paid_usd"] += p["paid_usd"]
        row["credits_bought"] += p.get("credits", 0)
        row["payments"] += 1

    ids = [ObjectId(u) for u in by_user if ObjectId.is_valid(u)]
    users = {
        str(u["_id"]): u
        async for u in db.users.find(
            {"_id": {"$in": ids}}, {"credits_topup": 1, "email": 1}
        )
    }
    unit = max(1, settings.credit_tokens)
    payers = []
    for uid, row in by_user.items():
        top = (users.get(uid) or {}).get("credits_topup") or {}
        used = int(top.get("used", 0) or 0) // unit
        bought = row["credits_bought"]
        row.update(
            credits_used=used,
            credits_left=max(0, bought - used),
            used_pct=round(100 * used / bought) if bought else 0,
            ai_cost_usd=round(cost_all.get(uid, 0.0), 4),
            paid_usd=round(row["paid_usd"], 2),
        )
        row["left_usd"] = round(row["paid_usd"] - row["ai_cost_usd"], 2)
        payers.append(row)
    payers.sort(key=lambda r: r["paid_usd"], reverse=True)

    revenue = round(sum(p["paid_usd"] for p in payments), 2)
    revenue_month = round(
        sum(p["paid_usd"] for p in payments if _aware(p["at"]) >= month_start), 2
    )
    ai_all = round(sum(cost_all.values()), 2)
    ai_month = round(sum(cost_month.values()), 2)
    plans = 0.0
    async for s in db.api_subscriptions.find({}, {"monthly_usd": 1}):
        plans += float(s.get("monthly_usd") or 0)
    return {
        "revenue_usd": revenue,
        "ai_cost_usd": ai_all,
        "left_usd": round(revenue - ai_all, 2),
        "month": {
            "revenue_usd": revenue_month,
            "ai_cost_usd": ai_month,
            "job_plans_usd": round(plans, 2),
            "left_usd": round(revenue_month - ai_month - plans, 2),
        },
        "payers": payers,
        "recent": [
            {
                "email": p.get("email", ""),
                "paid_usd": p["paid_usd"],
                "credits": p.get("credits", 0),
                "note": p.get("note", ""),
                "at": p["at"],
            }
            for p in payments[:30]
        ],
    }
