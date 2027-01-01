"""Job-source failures: classify them, say them plainly, tell the admin once.

A crawler that hits a quota or rate limit must say so. An empty result that looks
like "no jobs" is a lie, and calling a dead source for every remaining search term
only makes it worse. Pure helpers here; the crawlers and routes use them.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

import httpx
from pymongo.errors import DuplicateKeyError

from config import settings
from database import get_database

log = logging.getLogger(__name__)

QUOTA, RATE_LIMIT, AUTH, NETWORK, MISSING_KEY = (
    "quota",
    "rate_limit",
    "auth",
    "network",
    "missing_key",
)
# After one of these the source is skipped for the rest of the run.
STOP_KINDS = frozenset({QUOTA, RATE_LIMIT, AUTH})
# Only these email the admin (they need action; the others fix themselves).
ALERT_KINDS = frozenset({QUOTA, AUTH})

LABELS = {
    "jooble": "Jooble",
    "indeed": "Indeed",
    "jsearch": "JSearch",
    "ats": "career boards",
}
ALL_FAILED_MESSAGE = "We could not search right now. This did not use a search."


def classify_exception(exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        body = (exc.response.text or "")[:300].lower()
        if code == 429:
            return QUOTA if "quota" in body else RATE_LIMIT
        if code == 402:
            return QUOTA
        if code in (401, 403):
            return AUTH
    return NETWORK


def add_error(errors: list[dict], source: str, kind: str) -> None:
    entry = {"source": source, "kind": kind}
    if entry not in errors:
        errors.append(entry)


def _phrase(source: str, kind: str) -> str:
    label = LABELS.get(source, source)
    if kind in (QUOTA, RATE_LIMIT):
        return f"{label} is at its limit."
    if kind == AUTH:
        return f"{label} is unavailable right now."
    return f"{label} did not respond."


def _join(labels: list[str]) -> str:
    return (
        labels[0] if len(labels) == 1 else ", ".join(labels[:-1]) + " and " + labels[-1]
    )


RETIRED = frozenset(
    {"indeed"}
)  # sources we no longer use; old saved errors stay hidden


def visible(errors: list[dict]) -> list[dict]:
    """What the user may be told: nothing about our API keys, nothing about retired sources."""
    return [
        e
        for e in errors
        if e.get("kind") != MISSING_KEY
        and e.get("source") not in RETIRED
        and (settings.jooble_enabled or e.get("source") != "jooble")
    ]


def describe(errors: list[dict]) -> str | None:
    """'Indeed is at its limit.' for a status line; one phrase per source."""
    seen: dict[str, str] = {}
    for e in visible(errors):
        seen.setdefault(e["source"], e["kind"])
    return " ".join(_phrase(s, k) for s, k in seen.items()) or None


def summarize(
    *,
    jooble: dict,
    ats: dict,
    jsearch: dict | None = None,
) -> dict:
    results = {"jooble": jooble} if settings.jooble_enabled else {}
    results["ats"] = ats
    if jsearch is not None:
        results["jsearch"] = jsearch
    # A source that answered nothing and failed at nothing (monthly cap) was never searched.
    active = [
        k
        for k, r in results.items()
        if (k != "ats" or r.get("boards", 0) > 0)
        and (r.get("searched", True) or r.get("errors"))
    ]
    failed = [k for k in active if results[k].get("errors")]
    ok = [k for k in active if not results[k].get("errors")]
    got_jobs = sum(r.get("found", 0) + r.get("stored", 0) for r in results.values())
    all_errors = [e for r in results.values() for e in r.get("errors", [])]
    shown = visible(all_errors)

    # No source at all (nothing switched on or set up) is a failed search too: refund it.
    # A source that answered once was searched, even with no jobs and a later error.
    answered = got_jobs > 0 or any(r.get("searched") for r in results.values())
    all_failed = len(failed) == len(active) and not answered
    message = None
    if all_failed:
        message = ALL_FAILED_MESSAGE
    elif shown:
        trouble = describe(shown)
        message = (
            f"Searched {_join([LABELS[k] for k in ok])}. {trouble}" if ok else trouble
        )
    return {
        "all_failed": all_failed,
        # Something failed but something else still answered: a heads-up, not a failure.
        "partial": bool(shown) and not all_failed,
        "message": message,
        "errors": shown,
        "all_errors": all_errors,
    }


async def record_crawl_status(
    user_id: str, errors: list[dict], stored: int, partial: bool = False
) -> None:
    """Last search outcome on the user, so a failed auto-crawl is never silent."""
    from bson import ObjectId

    await get_database().users.update_one(
        {"_id": ObjectId(user_id)},
        {
            "$set": {
                "crawl_status": {
                    "at": datetime.now(timezone.utc),
                    "errors": errors,
                    "stored": stored,
                    "partial": partial,
                }
            }
        },
    )


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def send_source_alert_email(*, source: str, kind: str) -> None:
    from services.email import send_source_alert_admin_email

    send_source_alert_admin_email(
        to_email=(settings.admin_email or "").strip(), source=source, kind=kind
    )


async def _tell_admin_once(source: str, kind: str, key: str) -> None:
    """One email per key per day. Never raises; a mail problem must not break a search."""
    to = (settings.admin_email or "").strip()
    if not to:
        return
    try:
        await get_database().source_alerts.insert_one({"_id": key, "kind": kind})
    except DuplicateKeyError:
        return  # already told you today
    except Exception:
        log.warning("source alert bookkeeping failed", exc_info=True)
        return
    try:
        import asyncio

        await asyncio.to_thread(send_source_alert_email, source=source, kind=kind)
    except Exception as exc:
        log.warning("source alert email failed: %s", type(exc).__name__)


async def alert_admin(errors: list[dict]) -> None:
    """Email the admin about quota/auth failures: at most one per source per day."""
    for e in errors:
        if e.get("kind") in ALERT_KINDS:
            await _tell_admin_once(e["source"], e["kind"], f"{e['source']}:{_today()}")


MONTHLY_CAP = "monthly_cap"
USAGE_WARN = "usage_warn"


async def alert_usage_warning(source: str) -> None:
    """The month's free requests are mostly used: one mail a month."""
    await _tell_admin_once(source, USAGE_WARN, f"{source}:{_today()[:7]}:warn")


async def alert_monthly_cap(source: str) -> None:
    """Our own monthly call budget for a source is spent: tell the admin (once a day). Users are
    told nothing; searches carry on from the cache."""
    await _tell_admin_once(source, MONTHLY_CAP, f"{source}:{_today()}:cap")
