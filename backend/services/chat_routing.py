"""Send hard job-chat questions to a stronger model.

Rules that keep this safe:
- Off until the admin turns it on and names a stronger model per provider.
- The stronger model must be from the SAME provider the user's pick already
  uses, so user data never reaches a provider nobody chose.
- No extra model call to decide: a cheap check on the message itself.
"""

from __future__ import annotations

import re

from database import get_database

LONG_MESSAGE = 400
MANY_QUESTIONS = 3

_HARD = re.compile(
    r"\b(negotiat\w*|compar\w+|pros and cons|trade-?offs?|step[- ]by[- ]step|"
    r"career (?:change|switch|path|plan)|switch(?:ing)? careers?|roadmap|"
    r"mock interview|interview (?:plan|prep(?:aration)?)|rewrite|critique|"
    r"in depth|in detail|strategy|relocat\w+|competing offers?|counter-?offer)\b",
    re.I,
)


def classify(message: str) -> list[str]:
    """Reasons this message looks hard; empty list means a normal question."""
    reasons = []
    text = message or ""
    if len(text) >= LONG_MESSAGE:
        reasons.append("long message")
    if text.count("?") >= MANY_QUESTIONS:
        reasons.append("several questions")
    m = _HARD.search(text)
    if m:
        reasons.append(f"asks for {m.group(0).lower()}")
    return reasons


async def get_config() -> dict:
    try:
        doc = await get_database().system_state.find_one({"_id": "chat_routing"})
    except Exception:
        doc = None
    doc = doc or {}
    return {
        "enabled": bool(doc.get("enabled")),
        "strong": dict(doc.get("strong") or {}),
    }


async def usable_config() -> dict:
    """get_config without strong models that are switched off or deleted."""
    from services.ai_models import is_blocked

    cfg = await get_config()
    try:
        cfg["strong"] = {
            p: m for p, m in cfg["strong"].items() if not await is_blocked(p, m)
        }
    except Exception:  # catalog unreadable: do not escalate
        cfg["strong"] = {}
    return cfg


async def save_config(*, enabled: bool, strong: dict) -> None:
    clean = {
        str(p).strip().lower(): str(m).strip()
        for p, m in (strong or {}).items()
        if str(p).strip() and str(m).strip()
    }
    await get_database().system_state.update_one(
        {"_id": "chat_routing"},
        {"$set": {"enabled": bool(enabled), "strong": clean}},
        upsert=True,
    )


def strong_target(cfg: dict, provider: str, current_model: str) -> str | None:
    """The stronger model for this provider, or None (disabled, none set, or
    the user is already on it)."""
    if not cfg.get("enabled"):
        return None
    model = (cfg.get("strong") or {}).get((provider or "").strip().lower())
    if not model or model == current_model:
        return None
    return model
