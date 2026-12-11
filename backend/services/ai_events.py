"""AI problems and routing decisions, recorded so the admin can see what breaks
and improve the site. Never stores user content, only short technical details.
Logging must never break the request it describes."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from database import get_database

log = logging.getLogger(__name__)
KEEP_DAYS = 60
_index_ready = False


def brief(exc: BaseException | str, limit: int = 200) -> str:
    if isinstance(exc, BaseException):
        return f"{type(exc).__name__}: {exc}"[:limit]
    return str(exc)[:limit]


async def log_event(
    kind: str,
    *,
    operation: str,
    user: dict | None = None,
    provider: str = "",
    model: str = "",
    detail: str = "",
    **extra,
) -> None:
    global _index_ready
    try:
        db = get_database()
        if not _index_ready:
            await db.ai_events.create_index("at", expireAfterSeconds=KEEP_DAYS * 86400)
            _index_ready = True
        await db.ai_events.insert_one(
            {
                "at": datetime.now(timezone.utc),
                "kind": kind,
                "operation": operation,
                "user_id": str((user or {}).get("_id") or ""),
                "email": (user or {}).get("email", ""),
                "provider": provider,
                "model": model,
                "detail": detail[:240],
                **extra,
            }
        )
    except Exception:
        log.warning("ai event logging failed", exc_info=True)


async def summary(days: int = 7) -> dict:
    db = get_database()
    since = datetime.now(timezone.utc) - timedelta(days=days)
    by_op: dict[str, int] = {}
    failures = escalations = 0
    async for e in db.ai_events.find(
        {"at": {"$gte": since}}, {"kind": 1, "operation": 1}
    ):
        if e["kind"] == "ai_failure":
            failures += 1
            by_op[e["operation"]] = by_op.get(e["operation"], 0) + 1
        elif e["kind"] == "chat_escalated":
            escalations += 1
    return {
        "days": days,
        "failures": failures,
        "escalations": escalations,
        "by_operation": [
            {"operation": k, "count": v}
            for k, v in sorted(by_op.items(), key=lambda kv: -kv[1])
        ],
    }
