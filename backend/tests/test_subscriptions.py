"""Renewal reminders for job-source plans, and the $2 default low-balance line."""

from datetime import date, timedelta

import pytest

from services import ai_billing, subscriptions as subs

pytestmark = pytest.mark.anyio


def _in(days: int) -> str:
    return (date.today() + timedelta(days=days)).isoformat()


def test_default_low_balance_line_is_two_dollars():
    assert ai_billing.DEFAULT_LOW_USD == 2.0


async def test_status_follows_the_date(mongo_db):
    await subs.set_renewal("jsearch", _in(30), 25)
    await subs.set_renewal("jooble", _in(3), None)
    rows = {r["source"]: r for r in await subs.overview()}
    assert rows["jsearch"]["status"] == "ok"
    assert rows["jooble"]["status"] == "soon"
    assert "jobsapi" not in rows  # retired source
    await subs.set_renewal("jooble", _in(-2), 10)
    rows = {r["source"]: r for r in await subs.overview()}
    assert rows["jooble"]["status"] == "overdue" and rows["jooble"]["days_left"] == -2


async def test_unset_clear_and_bad_input(mongo_db):
    assert {r["status"] for r in await subs.overview()} == {"unset"}
    await subs.set_renewal("jsearch", _in(2), None)
    await subs.set_renewal("jsearch", "", None)
    assert (
        next(r for r in await subs.overview() if r["source"] == "jsearch")["status"]
        == "unset"
    )
    with pytest.raises(ValueError):
        await subs.set_renewal("jsearch", "next friday", None)
    with pytest.raises(ValueError):
        await subs.set_renewal("nope", _in(2), None)


async def test_one_email_per_plan_per_day(mongo_db, monkeypatch):
    sent = []
    monkeypatch.setattr(subs.settings, "admin_email", "admin@example.com")
    monkeypatch.setattr(
        "services.email.send_subscription_reminder_email", lambda **kw: sent.append(kw)
    )
    await subs.set_renewal("jsearch", _in(2), None)
    await subs.set_renewal("jooble", _in(40), None)
    await subs.check_renewals()
    await subs.check_renewals()
    assert [s["label"] for s in sent] == ["JSearch"]
