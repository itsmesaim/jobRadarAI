"""Renewal dates for the paid job-source plans, so the admin gets a reminder before one lapses.

One document per source in `api_subscriptions` (`_id` = source). The admin sets the next renewal
date in Admin, AI billing. Nothing here talks to a provider: the date is whatever the admin typed.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timezone

from pymongo.errors import DuplicateKeyError

from config import settings
from database import get_database

log = logging.getLogger(__name__)

SOURCES = {"jooble": "Jooble", "jsearch": "JSearch"}
_KEY_FIELD = {
    "jooble": "jooble_api_key",
    "jsearch": "openwebninja_api_key",
}
REMIND_DAYS = 5  # start reminding this many days before the renewal date


def _today() -> date:
    return datetime.now(timezone.utc).date()


def _status(days_left: int | None) -> str:
    if days_left is None:
        return "unset"
    if days_left < 0:
        return "overdue"
    return "soon" if days_left <= REMIND_DAYS else "ok"


async def set_renewal(
    source: str, renews_on: str | None, monthly_usd: float | None
) -> None:
    if source not in SOURCES:
        raise ValueError("Unknown job source.")
    if monthly_usd is not None and not (0 <= monthly_usd <= 100000):
        raise ValueError("Price must be between 0 and 100000.")
    db = get_database()
    if not renews_on:
        await db.api_subscriptions.delete_one({"_id": source})
        return
    try:
        date.fromisoformat(renews_on)
    except ValueError:
        raise ValueError("Renewal date must look like 2027-01-31.")
    await db.api_subscriptions.update_one(
        {"_id": source},
        {"$set": {"renews_on": renews_on, "monthly_usd": monthly_usd}},
        upsert=True,
    )


async def overview() -> list[dict]:
    docs = {d["_id"]: d async for d in get_database().api_subscriptions.find({})}
    rows = []
    for source, label in SOURCES.items():
        if source == "jooble" and not settings.jooble_enabled:
            continue  # no renewal row, no renewal reminder
        d = docs.get(source) or {}
        renews_on = d.get("renews_on")
        days_left = (
            (date.fromisoformat(renews_on) - _today()).days if renews_on else None
        )
        rows.append(
            {
                "source": source,
                "label": label,
                "key_set": bool(getattr(settings, _KEY_FIELD[source], "")),
                "renews_on": renews_on,
                "monthly_usd": d.get("monthly_usd"),
                "days_left": days_left,
                "status": _status(days_left),
            }
        )
    return rows


async def check_renewals() -> None:
    """Email the admin when a plan renews within REMIND_DAYS or is past its date: once per source per day."""
    from services.email import send_subscription_reminder_email

    if not (settings.admin_email or "").strip():
        return
    db = get_database()
    for row in await overview():
        if row["status"] not in ("soon", "overdue"):
            continue
        try:
            await db.billing_alerts.insert_one(
                {"_id": f"sub:{row['source']}:{_today()}"}
            )
        except DuplicateKeyError:
            continue
        except Exception:
            log.warning("subscription alert bookkeeping failed", exc_info=True)
            continue
        try:
            await asyncio.to_thread(
                send_subscription_reminder_email,
                to_email=settings.admin_email,
                label=row["label"],
                renews_on=row["renews_on"],
                days_left=row["days_left"],
            )
        except Exception as exc:
            log.warning("subscription reminder email failed: %s", type(exc).__name__)
