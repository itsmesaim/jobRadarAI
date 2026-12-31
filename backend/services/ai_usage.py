"""
Track AI token usage and estimated cost per user.

Token counts come from LLM response_metadata when available.
Embedding usage is estimated from character count when the API
does not return token usage.

Set AI_MONTHLY_BUDGET_USD in .env to show remaining budget in admin.
"""

import asyncio
import random
from contextvars import ContextVar
from datetime import datetime, timezone

from bson import ObjectId

from config import settings
from services.tracing import trace
from database import get_database


def _current_month_key() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def _cost_rates_configured() -> bool:
    return any(
        rate > 0
        for rate in (
            settings.ai_cost_per_1k_prompt_tokens,
            settings.ai_cost_per_1k_completion_tokens,
            settings.ai_cost_per_1k_embedding_tokens,
        )
    )


def parse_token_usage(message) -> dict:
    """Extract token usage from a LangChain AIMessage (or raw dict)."""
    meta = {}
    if hasattr(message, "response_metadata"):
        meta = message.response_metadata or {}
    elif isinstance(message, dict):
        meta = message.get("response_metadata") or message

    # LangChain's own count first: xAI leaves reasoning tokens out of its completion count.
    usage = (
        getattr(message, "usage_metadata", None)
        or meta.get("token_usage")
        or meta.get("usage")
        or (meta.get("llm_output") or {}).get("token_usage")
        or {}
    )

    prompt = int(
        usage.get("prompt_tokens")
        or usage.get("input_tokens")
        or usage.get("prompt_token_count")
        or 0
    )
    completion = int(
        usage.get("completion_tokens")
        or usage.get("output_tokens")
        or usage.get("candidates_token_count")
        or usage.get("completion_token_count")
        or 0
    )
    total = int(usage.get("total_tokens") or usage.get("total_token_count") or 0)
    if total == 0:
        total = prompt + completion
    details = (
        usage.get("prompt_tokens_details") or usage.get("input_token_details") or {}
    )
    cached = int(
        details.get("cached_tokens")
        or details.get("cache_read")
        or usage.get("cache_read_input_tokens")
        or 0
    )

    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": total,
        "cached_tokens": min(cached, prompt),
    }


# Tokens charged inside one job (an apply pack), so a failed job can give exactly those back.
_LEDGER: ContextVar[list | None] = ContextVar("ai_usage_ledger", default=None)


def start_ledger() -> list:
    """Start recording what this task charges. Call inside the task that does the work."""
    ledger: list = []
    _LEDGER.set(ledger)
    return ledger


def _minus(path: str, amount) -> dict:
    """Pipeline value: the stored number less `amount`, never below zero."""
    return {"$max": [0, {"$subtract": [{"$ifNull": [f"${path}", 0]}, amount]}]}


def _only_if(path: str, was, value, otherwise: str) -> dict:
    """`value` while `path` is still what it was at charge time, else `otherwise` unchanged."""
    return {
        "$cond": [
            {"$eq": [{"$ifNull": [f"${path}", None]}, was]},
            value,
            f"${otherwise}",
        ]
    }


def still_live(until) -> bool:
    """Whether a stored top-up end date (ISO text, or none) is still ahead."""
    if not until:
        return True
    try:
        end = datetime.fromisoformat(str(until).replace("Z", "+00:00"))
        return end > datetime.now(timezone.utc)
    except ValueError:
        return False


def _refund_stage(e: dict) -> dict:
    """Undo one charge. A day, month or top-up that was replaced since gets nothing back,
    except top-up credits that had not ended: those move to the new top-up."""
    stage: dict = {}
    for k in (
        "prompt_tokens",
        "completion_tokens",
        "total_tokens",
        "embedding_tokens",
        "llm_calls",
        "embedding_calls",
    ):
        stage[f"usage.ai.{k}"] = _minus(f"usage.ai.{k}", e[k])
        back = e["counted" if k == "total_tokens" else k]
        for bucket, marker, was in (
            ("ai_daily", "usage.last_reset", e["_day"]),
            ("ai_month", "usage.ai_month.month", e["_month"]),
        ):
            path = f"usage.{bucket}.{k}"
            stage[path] = _only_if(marker, was, _minus(path, back), path)
    stage["usage.ai.estimated_cost_usd"] = _minus(
        "usage.ai.estimated_cost_usd", e["cost"]
    )
    if e["topup"]:
        n = {"$ifNull": ["$credits_topup.n", 0]}
        same = {"$eq": [n, e["_bucket"]]}
        used = "credits_topup.used"
        stage[used] = {"$cond": [same, _minus(used, e["topup"]), f"${used}"]}
        if still_live(e["_until"]):
            tokens = "credits_topup.tokens"
            # Not into a later bucket if the charged one had ended when it was replaced.
            gone = {"$lte": [e["_bucket"], {"$ifNull": ["$credits_topup.ended_n", -1]}]}
            stage[tokens] = {
                "$cond": [
                    {"$or": [same, gone]},
                    f"${tokens}",
                    {"$add": [f"${tokens}", e["topup"]]},
                ]
            }
    for key, part in e["_offers"].items():
        field = f"promo_credits.{key}.used"
        stage[field] = _minus(field, part)
    return {"$set": stage}


@trace("billing.refund", "tool")
async def refund_ai_usage(user_id: str, ledger: list) -> int:
    """Give back exactly what the ledger recorded (quota units, tokens, top-up credits), using the
    amounts stored when each call was charged, never a recomputed price. One atomic update, so
    parallel refunds cannot push a counter below zero. Returns credits refunded."""
    if not user_id or not ledger:
        return 0
    credits = sum(e["credits"] for e in ledger)
    ids = [e["_log"] for e in ledger if e.get("_log") is not None]
    db = get_database()
    await db.users.update_one(
        {"_id": ObjectId(user_id)}, [_refund_stage(e) for e in ledger]
    )
    if ids:
        await db.ai_usage_log.update_many(
            {"_id": {"$in": ids}}, {"$set": {"refunded_at": datetime.now(timezone.utc)}}
        )
    ledger.clear()
    return int(credits)


@trace("billing.record_usage", "tool")
async def record_ai_usage(
    user_id: str,
    *,
    operation: str,
    provider: str,
    model: str,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    embedding_tokens: int = 0,
    cached_tokens: int = 0,
    llm_calls: int = 1,
    embedding_calls: int = 0,
    job_id: str = "",
    step: str = "",
    charge: bool = True,
) -> None:
    """Charge one model call in credits at the model's real price (services/ai_credits.py).
    prompt/completion tokens stay real; the daily and monthly caps and top-ups count quota
    units (1 credit = settings.credit_tokens units). The row written to ai_usage_log keeps the
    price snapshot, the USD cost and the credits charged."""
    if not user_id:
        return

    from services import ai_credits
    from services.ai_billing import record_spend  # lazy: keeps imports acyclic

    snap = await ai_credits.price_snapshot(provider, model)
    cs = await ai_credits.get_credit_settings()
    cost = ai_credits.cost_usd(
        snap, prompt_tokens, completion_tokens, cached_tokens, embedding_tokens
    )
    # Minimum 1 credit per model call. Embeddings are platform overhead: the cost is logged,
    # the user pays nothing (rounding up would charge a full credit for a fraction of a cent).
    wanted = (
        ai_credits.credits_for(cost, cs["margin_pct"], cs["credit_value_usd"])
        if llm_calls
        else 0
    )
    # charge=False: the call gave nothing usable, so we pay for it.
    credits, absorbed = ai_credits.apply_cap(wanted) if charge else (0, wanted)
    units = credits * max(1, settings.credit_tokens)
    await record_spend(
        provider,
        model,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        embedding_tokens=embedding_tokens,
        calls=llm_calls + embedding_calls,
    )
    total_tokens = units
    month = _current_month_key()
    db = get_database()

    inc: dict = {
        "usage.ai.prompt_tokens": prompt_tokens,
        "usage.ai.completion_tokens": completion_tokens,
        "usage.ai.total_tokens": total_tokens,
        "usage.ai.embedding_tokens": embedding_tokens,
        "usage.ai.llm_calls": llm_calls,
        "usage.ai.embedding_calls": embedding_calls,
        "usage.ai.estimated_cost_usd": cost,
        f"usage.ai.by_operation.{operation}.calls": llm_calls + embedding_calls,
        f"usage.ai.by_operation.{operation}.tokens": total_tokens,
        f"usage.ai.by_operation.{operation}.cost_usd": cost,
        "usage.ai_daily.prompt_tokens": prompt_tokens,
        "usage.ai_daily.completion_tokens": completion_tokens,
        "usage.ai_daily.embedding_tokens": embedding_tokens,
        "usage.ai_daily.llm_calls": llm_calls,
        "usage.ai_daily.embedding_calls": embedding_calls,
        "usage.ai_daily.estimated_cost_usd": cost,
    }
    from services import promos
    from services.limits import (  # lazy: limits imports this module
        _free_units,
        _has_unlimited_access,
        topup_charge,
    )

    month_values = {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": 0,  # set per attempt: what the caps count
        "embedding_tokens": embedding_tokens,
        "llm_calls": llm_calls,
        "embedding_calls": embedding_calls,
        "estimated_cost_usd": cost,
    }
    wanted_credits, wanted_absorbed = credits, absorbed
    # Who pays is decided from what was read, and written only if none of it changed meanwhile.
    # Otherwise parallel calls would all spend the same credit: read again and redo.
    for attempt in range(200):
        user = await db.users.find_one(
            {"_id": ObjectId(user_id)},
            {
                "usage.ai_month": 1,
                "usage.ai_daily": 1,
                "usage.last_reset": 1,
                "admin_overrides": 1,
                "credits_topup": 1,
                "promo_credits": 1,
                "plan": 1,
                "email": 1,
            },
        )
        usage = (user or {}).get("usage", {})
        ai_month = usage.get("ai_month", {})
        top = (user or {}).get("credits_topup") or {}
        # Free access or a free CV from an offer: the cost is logged, no credit is used.
        free = promos.no_charge() or (bool(user) and _has_unlimited_access(user))
        credits, absorbed, units = (
            (0, wanted, 0) if free else (wanted_credits, wanted_absorbed, total_tokens)
        )
        # Offers pay first. What they cover does not touch the daily and monthly caps.
        offers = {} if free else promos.split_charge(user or {}, total_tokens)
        rest = total_tokens - sum(offers.values())
        counted = 0 if free else rest  # what the daily and monthly caps count
        charged = 0
        if not free and top:
            charged = topup_charge(user, rest, await _free_units(user))
        if not user:
            break

        change = dict(inc)
        change["usage.ai_daily.total_tokens"] = counted
        for key, part in offers.items():
            change[f"promo_credits.{key}.used"] = part
        if charged:
            change["credits_topup.used"] = charged
        fields = {
            "usage.ai.last_updated": datetime.now(timezone.utc),
            "usage.ai.provider_last": provider,
            "usage.ai.model_last": model,
        }
        values = {**month_values, "total_tokens": counted}
        if ai_month.get("month") != month:
            fields["usage.ai_month"] = {"month": month, **values}
        else:
            change |= {f"usage.ai_month.{k}": v for k, v in values.items()}
        res = await db.users.update_one(
            {
                "_id": ObjectId(user_id),
                "usage.ai_daily.total_tokens": usage.get("ai_daily", {}).get(
                    "total_tokens"
                ),
                "usage.ai_month.month": ai_month.get("month"),
                "usage.ai_month.total_tokens": ai_month.get("total_tokens"),
                "credits_topup": (user or {}).get("credits_topup"),
                "promo_credits": (user or {}).get("promo_credits"),
            },
            {"$inc": change, "$set": fields},
        )
        if res.matched_count:
            break
        await asyncio.sleep(random.random() * min(attempt, 20) / 1000)
    else:
        raise RuntimeError("Credits could not be charged: the account kept changing.")

    # Only now, after the charge, may a refund see it.
    entry = {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
        "counted": counted,
        "embedding_tokens": embedding_tokens,
        "llm_calls": llm_calls,
        "embedding_calls": embedding_calls,
        "cost": cost,
        "topup": charged,
        "credits": credits,
        "_offers": offers,
        "_day": usage.get("last_reset"),
        "_month": month,
        "_bucket": top.get("n", 0),
        "_until": top.get("expires_at"),
    }
    ledger = _LEDGER.get()
    if ledger is not None:
        ledger.append(entry)
    log_row = {
        "user_id": user_id,
        "at": datetime.now(timezone.utc),
        "operation": operation,
        "step": step,  # which call of the operation (a pack: draft, ats_critique, ...)
        "job_id": job_id,
        "provider": provider,
        "model": model,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "cached_tokens": cached_tokens,
        "embedding_tokens": embedding_tokens,
        "price": snap,  # the snapshot this call was charged at
        "margin_pct": cs["margin_pct"],
        "credit_value_usd": cs["credit_value_usd"],
        "cost_usd": cost,
        "credits_charged": credits,
        "credits_absorbed": absorbed,  # over the per-pack cap, paid by us
        "credits_value_usd": credits * cs["credit_value_usd"],
        "units_charged": units,
        "topup_charged": charged,
        "offer_charged": sum(offers.values()),
    }
    entry["_log"] = (await db.ai_usage_log.insert_one(log_row)).inserted_id


async def record_from_llm_response(
    user_id: str,
    message,
    *,
    operation: str,
    provider: str = "",
    model: str = "",
    prompt_chars: int = 0,
    completion_chars: int = 0,
    job_id: str = "",
    step: str = "",
    charge: bool = True,
) -> None:
    if not user_id or message is None:
        return
    usage = parse_token_usage(message)
    # The fallback wrapper records who really answered; it wins over the caller's pick.
    meta = getattr(message, "response_metadata", None)
    if isinstance(meta, dict):
        model = meta.get("jr_model") or model
    if usage["prompt_tokens"] == 0 and prompt_chars > 0:
        usage["prompt_tokens"] = max(prompt_chars // 4, 1)
    if usage["completion_tokens"] == 0 and completion_chars > 0:
        usage["completion_tokens"] = max(completion_chars // 4, 1)
    if usage["total_tokens"] == 0:
        usage["total_tokens"] = usage["prompt_tokens"] + usage["completion_tokens"]

    await record_ai_usage(
        user_id,
        operation=operation,
        provider=provider or settings.rating_provider or settings.llm_provider,
        model=model or settings.rating_model or settings.openai_model or "unknown",
        prompt_tokens=usage["prompt_tokens"],
        completion_tokens=usage["completion_tokens"],
        cached_tokens=usage.get("cached_tokens", 0),
        llm_calls=1,
        job_id=job_id,
        step=step,
        charge=charge,
    )


async def record_embedding_usage(
    user_id: str,
    *,
    num_documents: int = 1,
    total_chars: int = 0,
    operation: str = "embedding",
) -> None:
    if not user_id:
        return
    estimated_tokens = max((total_chars // 4) * num_documents, 50 * num_documents)
    await record_ai_usage(
        user_id,
        operation=operation,
        provider="openai",  # get_embeddings() is always OpenAI
        model="text-embedding-3-small",
        embedding_tokens=estimated_tokens,
        embedding_calls=num_documents,
        llm_calls=0,
    )


def format_ai_usage(user: dict) -> dict:
    """Shape AI usage for API responses."""
    cost_enabled = _cost_rates_configured()
    ai = user.get("usage", {}).get("ai", {})
    ai_daily = user.get("usage", {}).get("ai_daily", {})
    ai_month = user.get("usage", {}).get("ai_month", {})
    by_op = ai.get("by_operation", {})

    return {
        "cost_estimation_enabled": cost_enabled,
        "lifetime": {
            "prompt_tokens": ai.get("prompt_tokens", 0),
            "completion_tokens": ai.get("completion_tokens", 0),
            "total_tokens": ai.get("total_tokens", 0),
            "embedding_tokens": ai.get("embedding_tokens", 0),
            "llm_calls": ai.get("llm_calls", 0),
            "embedding_calls": ai.get("embedding_calls", 0),
            "estimated_cost_usd": round(ai.get("estimated_cost_usd", 0.0), 4),
            "by_operation": by_op,
            "provider_last": ai.get("provider_last"),
            "model_last": ai.get("model_last"),
        },
        "today": {
            "total_tokens": ai_daily.get("total_tokens", 0),
            "llm_calls": ai_daily.get("llm_calls", 0),
            "embedding_calls": ai_daily.get("embedding_calls", 0),
            "estimated_cost_usd": round(ai_daily.get("estimated_cost_usd", 0.0), 4),
        },
        "this_month": {
            "month": ai_month.get("month", _current_month_key()),
            "total_tokens": ai_month.get("total_tokens", 0),
            "llm_calls": ai_month.get("llm_calls", 0),
            "estimated_cost_usd": round(ai_month.get("estimated_cost_usd", 0.0), 4),
        },
    }


async def get_platform_ai_summary() -> dict:
    """Aggregate AI usage across all users for admin dashboard."""
    db = get_database()
    month = _current_month_key()
    pipeline = [
        {
            "$group": {
                "_id": None,
                "total_tokens": {"$sum": {"$ifNull": ["$usage.ai.total_tokens", 0]}},
                "llm_calls": {"$sum": {"$ifNull": ["$usage.ai.llm_calls", 0]}},
                "embedding_calls": {
                    "$sum": {"$ifNull": ["$usage.ai.embedding_calls", 0]}
                },
                "lifetime_cost_usd": {
                    "$sum": {"$ifNull": ["$usage.ai.estimated_cost_usd", 0]}
                },
                "month_cost_usd": {
                    "$sum": {
                        "$cond": [
                            {"$eq": ["$usage.ai_month.month", month]},
                            {"$ifNull": ["$usage.ai_month.estimated_cost_usd", 0]},
                            0,
                        ]
                    }
                },
                "month_tokens": {
                    "$sum": {
                        "$cond": [
                            {"$eq": ["$usage.ai_month.month", month]},
                            {"$ifNull": ["$usage.ai_month.total_tokens", 0]},
                            0,
                        ]
                    }
                },
                "today_tokens": {
                    "$sum": {"$ifNull": ["$usage.ai_daily.total_tokens", 0]}
                },
                "today_cost_usd": {
                    "$sum": {"$ifNull": ["$usage.ai_daily.estimated_cost_usd", 0]}
                },
            }
        }
    ]

    agg = await db.users.aggregate(pipeline).to_list(length=1)
    totals = agg[0] if agg else {}

    budget = settings.ai_monthly_budget_usd
    month_spent = round(totals.get("month_cost_usd", 0) or 0, 4)
    budget_remaining = None
    if budget and budget > 0:
        budget_remaining = round(max(0, budget - month_spent), 4)

    from services.ai_models import (
        catalog_default,
    )  # lazy: ai_models imports this module's neighbours

    default = await catalog_default(
        "rating"
    )  # the Admin default wins; .env only if none is set
    return {
        "providers": {
            "main_llm": settings.llm_provider,
            "rating_llm": (default or {}).get("provider")
            or settings.rating_provider
            or settings.llm_provider,
            "rating_model": (default or {}).get("model")
            or settings.rating_model
            or settings.openai_model
            or "-",
        },
        "cost_rates_per_1k": {
            "prompt": settings.ai_cost_per_1k_prompt_tokens,
            "completion": settings.ai_cost_per_1k_completion_tokens,
            "embedding": settings.ai_cost_per_1k_embedding_tokens,
        },
        "monthly_budget_usd": budget if budget > 0 else None,
        "monthly_spent_usd": month_spent,
        "monthly_remaining_usd": budget_remaining,
        "today": {
            "total_tokens": totals.get("today_tokens", 0),
            "estimated_cost_usd": round(totals.get("today_cost_usd", 0) or 0, 4),
        },
        "this_month": {
            "month": month,
            "total_tokens": totals.get("month_tokens", 0),
            "estimated_cost_usd": month_spent,
        },
        "lifetime": {
            "total_tokens": totals.get("total_tokens", 0),
            "llm_calls": totals.get("llm_calls", 0),
            "embedding_calls": totals.get("embedding_calls", 0),
            "estimated_cost_usd": round(totals.get("lifetime_cost_usd", 0) or 0, 4),
        },
        "cost_estimation_enabled": _cost_rates_configured(),
        "note": (
            "Token counts are tracked automatically. "
            + (
                "Cost estimates use your AI_COST_PER_1K_* rates from .env. "
                if _cost_rates_configured()
                else "Set AI_COST_PER_1K_* in .env to enable cost estimates. "
            )
            + "Ollama is free (local). Provider balance is not fetched - "
            "set AI_MONTHLY_BUDGET_USD to track remaining budget manually."
        ),
    }
