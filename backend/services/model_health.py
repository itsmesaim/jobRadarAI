"""Startup probe of the default AI models.

One tiny call per distinct default model, with no user data and no user id, so nobody is
charged and nothing is added to any user's usage. Results are kept in memory for the Admin
page. A failure is logged and shown; it never stops the server from starting.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from config import settings
from services.ai_models import (
    PURPOSE_LABELS,
    PURPOSES,
    default_source,
    normalize_provider,
    probe_model,
    resolve_model_chain,
)

log = logging.getLogger("jobradar.models")

HEALTH: dict = {"checked_at": None, "results": []}


def _model_for(provider: str, model: str, purpose: str) -> str:
    """The model name the app will really send, mirroring get_rating_llm / get_llm."""
    if model:
        return model
    if purpose == "cv_parsing":
        return ""  # _make_llm falls back to that provider's .env model
    home = normalize_provider(settings.rating_provider or settings.llm_provider)
    return settings.rating_model if provider == home else ""


async def check_default_models(probe=probe_model) -> dict:
    """Probe each distinct default (provider, model). Never raises."""
    results: list[dict] = []
    seen: dict[tuple, dict] = {}
    try:
        for purpose in PURPOSES:
            chain = await resolve_model_chain({}, purpose)
            if not chain:  # every provider switched off
                results.append(
                    {
                        "source": "env",
                        "purpose": purpose,
                        "label": PURPOSE_LABELS.get(purpose, purpose),
                        "provider": "",
                        "model": "",
                        "ok": False,
                        "error": "Every provider is switched off.",
                    }
                )
                continue
            provider, model = chain[0]
            model = _model_for(provider, model, purpose)
            key = (provider, model)
            if key not in seen:
                try:
                    seen[key] = await asyncio.wait_for(probe(provider, model), 45)
                except (
                    Exception
                ) as exc:  # timeout or anything else: report, do not crash
                    seen[key] = {
                        "ok": False,
                        "error": f"Probe failed: {type(exc).__name__}",
                    }
            res = seen[key]
            source = await default_source(purpose)
            results.append(
                {
                    "source": source,  # "env" = no usable admin default: red Admin item
                    "purpose": purpose,
                    "label": PURPOSE_LABELS.get(purpose, purpose),
                    "provider": provider,
                    "model": model or "(provider .env default)",
                    "ok": bool(res.get("ok")),
                    "error": res.get("error", ""),
                }
            )
            if not res.get("ok"):
                log.warning(
                    "[models] STARTUP WARNING: default %s model %s/%s failed its probe: %s",
                    purpose,
                    provider,
                    model or "(env default)",
                    res.get("error"),
                )
    except Exception as exc:
        log.warning("[models] default-model probe could not run: %r", exc)
    HEALTH["checked_at"] = datetime.now(timezone.utc).isoformat()
    HEALTH["results"] = results
    return HEALTH


async def current() -> dict:
    """The stored probe results, with "catalog or .env" worked out now: it is free, and a
    default lost since startup must show at once."""
    results = [
        {**r, "source": await default_source(r["purpose"])} for r in HEALTH["results"]
    ]
    return {**HEALTH, "results": results}


async def _safe_check() -> None:
    try:
        from services.pdf_compile import sandbox_selfcheck

        HEALTH["latex"] = await asyncio.to_thread(sandbox_selfcheck)
        if not HEALTH["latex"]["ok"]:
            log.warning(
                "[latex] STARTUP WARNING: the LaTeX sandbox failed its check, PDF export will fail: %s",
                HEALTH["latex"]["error"],
            )
    except Exception as exc:
        HEALTH["latex"] = {"ok": False, "error": repr(exc)[:200]}
    try:
        await check_default_models()
    except Exception as exc:  # a probe problem is a log line, never a crash
        log.warning("[models] default-model probe failed: %r", exc)


def start_background_check() -> None:
    """Fire and forget from startup: slow providers never delay the server."""
    try:
        asyncio.get_running_loop().create_task(_safe_check())
    except Exception as exc:
        log.warning("[models] could not schedule the default-model probe: %r", exc)
