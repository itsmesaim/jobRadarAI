"""Suggested model prices from a public list (OpenRouter). Admin only, never auto-applied.

Providers publish no official price API, so everything here is a SUGGESTION: unverified, check
the provider's own page. This module is imported only by routes/admin.py; no user request ever
reaches it. The result is cached in `ai_price_suggestions` so a down source changes nothing.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

import httpx

from database import get_database
from services import ai_credits

log = logging.getLogger(__name__)

SOURCE_URL = "https://openrouter.ai/api/v1/models"
SOURCE_NAME = "OpenRouter public model list"
LABEL = "Unverified suggestion. Check the provider's own price page before approving."
_PREFIX = {
    "openai": "openai/",
    "anthropic": "anthropic/",
    "mistral": "mistralai/",
    "xai": "x-ai/",
    "deepseek": "deepseek/",
}


async def fetch_openrouter() -> dict[str, dict]:
    """{openrouter_id: {input_per_m, output_per_m, cached_input_per_m}}. Raises on any failure."""
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.get(SOURCE_URL)
        r.raise_for_status()
        rows = r.json()["data"]
    out = {}
    for m in rows:
        p = m.get("pricing") or {}
        try:
            out[m["id"]] = {
                "input_per_m": float(p["prompt"]) * 1e6,
                "output_per_m": float(p["completion"]) * 1e6,
                "cached_input_per_m": (
                    float(p["input_cache_read"]) * 1e6
                    if p.get("input_cache_read")
                    else None
                ),
            }
        except (KeyError, TypeError, ValueError):
            continue
    return out


def _lookup(listing: dict, provider: str, model: str) -> dict | None:
    prefix = _PREFIX.get(provider)
    return listing.get(prefix + model) if prefix else None


async def refresh(models: list[tuple[str, str]], fetch=fetch_openrouter) -> dict:
    """Pull the list and store a suggestion for every catalog model. A failing source keeps the
    last good suggestions and records the error; it never raises."""
    db = get_database()
    prev = await db.ai_price_suggestions.find_one({"_id": "latest"}) or {}
    try:
        listing = await fetch()
    except Exception as exc:
        log.warning("[prices] suggestion source failed: %r", exc)
        await db.ai_price_suggestions.update_one(
            {"_id": "latest"},
            {
                "$set": {
                    "error": "The price source could not be reached. Showing the last result, if any.",
                    "error_at": datetime.now(timezone.utc),
                }
            },
            upsert=True,
        )
        return {
            "ok": False,
            "error": "The price source could not be reached.",
            "stale": bool(prev.get("rows")),
        }
    rows = {}
    for provider, model in models:
        hit = _lookup(listing, provider, model)
        if hit:
            rows[f"{provider}|{model}"] = {"provider": provider, "model": model, **hit}
    await db.ai_price_suggestions.replace_one(
        {"_id": "latest"},
        {
            "_id": "latest",
            "fetched_at": datetime.now(timezone.utc),
            "source": SOURCE_NAME,
            "rows": rows,
            "error": None,
        },
        upsert=True,
    )
    return {"ok": True, "listed": len(rows), "not_listed": len(models) - len(rows)}


async def lookup_one(provider: str, model: str, fetch=fetch_openrouter) -> dict | None:
    """Suggested price for one model, or None when not listed or the source is down."""
    try:
        return _lookup(await fetch(), provider, model)
    except Exception as exc:
        log.warning("[prices] suggestion source failed: %r", exc)
        return None


def _pct(new: float | None, old: float | None) -> float | None:
    if new is None or old is None or old == 0:
        return None
    return round((new - old) / old * 100, 1)


async def suggestions(models: list[tuple[str, str]]) -> dict:
    """Suggested vs stored, with percent difference. Reads only the cache."""
    doc = await get_database().ai_price_suggestions.find_one({"_id": "latest"}) or {}
    rows = doc.get("rows") or {}
    out = []
    for provider, model in models:
        cur = await ai_credits.get_price(provider, model)
        sug = rows.get(f"{provider}|{model}")
        out.append(
            {
                "provider": provider,
                "model": model,
                "stored": (
                    None
                    if not cur
                    else {
                        k: cur.get(k)
                        for k in ("input_per_m", "output_per_m", "cached_input_per_m")
                    }
                ),
                "suggested": (
                    None
                    if not sug
                    else {
                        k: sug.get(k)
                        for k in ("input_per_m", "output_per_m", "cached_input_per_m")
                    }
                ),
                "input_diff_pct": _pct(
                    sug and sug["input_per_m"], cur and cur["input_per_m"]
                ),
                "output_diff_pct": _pct(
                    sug and sug["output_per_m"], cur and cur["output_per_m"]
                ),
            }
        )
    return {
        "label": LABEL,
        "source": doc.get("source", SOURCE_NAME),
        "fetched_at": doc.get("fetched_at"),
        "error": doc.get("error"),
        "rows": out,
    }


async def apply_one(provider: str, model: str) -> dict:
    """The admin approved this one suggestion. Writes the price and its history entry."""
    doc = await get_database().ai_price_suggestions.find_one({"_id": "latest"}) or {}
    sug = (doc.get("rows") or {}).get(f"{provider}|{model}")
    if not sug:
        raise ValueError("No suggestion for this model. Fetch suggested prices first.")
    cur = await ai_credits.get_price(provider, model)
    return await ai_credits.set_model_price(
        provider,
        model,
        input_per_m=sug["input_per_m"],
        output_per_m=sug["output_per_m"],
        cached_input_per_m=sug.get("cached_input_per_m"),
        embedding_per_m=(cur or {}).get("embedding_per_m", 0.0),
        source="suggestion (unverified)",
    )
