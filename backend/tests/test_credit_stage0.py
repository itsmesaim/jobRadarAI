"""Stage 0 of docs/CREDITS_DESIGN.md: the worst leaks in the old credit engine.
Each test names its bug. All run against a real throwaway MongoDB."""

import asyncio
import signal
import socket
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from config import settings
from deps import get_current_user
from routes import admin as admin_routes
from routes import jobs as jobs_routes
from services import ai_usage, limits, user_time
from tests.conftest import flat_price

ONE = settings.credit_tokens


def _later(days: float = 1) -> datetime:
    return datetime.now(timezone.utc) + timedelta(days=days)


@pytest.fixture
async def account(mongo_db, monkeypatch):
    """A user whose 1 credit daily allowance is used up. At test prices 1000 tokens = 1 credit."""
    monkeypatch.setattr(settings, "admin_email", "boss@example.com")
    monkeypatch.setattr(settings, "credits_only", True)
    await flat_price("p", "m")
    uid = ObjectId()
    await mongo_db.users.insert_one(
        {
            "_id": uid,
            "email": "riley@example.com",
            "admin_overrides": {
                "daily_token_limit": ONE,
                "monthly_token_limit": 1000 * ONE,
                "search_limit": 3,
            },
            "usage": {
                "last_reset": datetime.now(timezone.utc),
                "ai_daily": {"total_tokens": ONE},
            },
        }
    )

    async def doc():
        return await mongo_db.users.find_one({"_id": uid})

    async def put(**fields):
        await mongo_db.users.update_one({"_id": uid}, {"$set": fields})

    return SimpleNamespace(db=mongo_db, uid=uid, doc=doc, put=put)


async def _call(uid, credits=1):
    await ai_usage.record_ai_usage(
        str(uid),
        operation="chat",
        provider="p",
        model="m",
        prompt_tokens=credits * 1000,
    )


def _topup(credits, expires=None, used=0):
    return {"tokens": credits * ONE, "used": used * ONE, "expires_at": expires}


THIS_MONTH = {
    "usage.ai_month": {"month": ai_usage._current_month_key(), "total_tokens": ONE}
}


# ── B1: parallel calls overdraw ──────────────────────────────


@pytest.mark.anyio
async def test_b1_parallel_calls_never_take_more_bought_credits_than_held(account):
    # A month already stored: a new one is replaced in one step, which would hide the race.
    await account.put(credits_topup=_topup(5), **THIS_MONTH)
    await asyncio.gather(*[_call(account.uid, 5) for _ in range(20)])
    assert (await account.doc())["credits_topup"]["used"] == 5 * ONE
    rows = await account.db.ai_usage_log.find().to_list(None)
    assert sum(r["topup_charged"] for r in rows) == 5 * ONE


@pytest.mark.anyio
async def test_b1_parallel_calls_never_take_more_offer_credits_than_held(account):
    await account.put(
        promo_credits={"o1": {"tokens": 5 * ONE, "used": 0, "expires_at": _later()}},
        **THIS_MONTH,
    )
    await asyncio.gather(*[_call(account.uid, 5) for _ in range(20)])
    assert (await account.doc())["promo_credits"]["o1"]["used"] == 5 * ONE


@pytest.mark.anyio
async def test_b1_parallel_calls_lose_nothing_in_a_new_month(account):
    await account.put(**{"usage.ai_month": {"month": "2000-01", "total_tokens": 99}})
    await asyncio.gather(*[_call(account.uid) for _ in range(6)])
    assert (await account.doc())["usage"]["ai_month"]["total_tokens"] == 6 * ONE


# ── B3 to B6: a refund never creates credits ─────────────────


@pytest.mark.anyio
async def test_b3_a_charge_that_failed_is_not_refunded(account, monkeypatch):
    # 20 used before: with none used, "never below zero" alone would hide a wrong refund.
    await account.put(credits_topup=_topup(70, used=20))
    ledger = ai_usage.start_ledger()
    users = type(account.db.users)
    real = users.update_one

    async def down(self, flt, change, *a, **k):
        if self.name == "users":
            raise ConnectionError("database went away")
        return await real(self, flt, change, *a, **k)

    monkeypatch.setattr(users, "update_one", down)
    with pytest.raises(ConnectionError):
        await _call(account.uid, 20)
    monkeypatch.setattr(users, "update_one", real)
    await ai_usage.refund_ai_usage(str(account.uid), ledger)
    assert limits.topup_remaining(await account.doc()) == 50 * ONE


@pytest.mark.anyio
async def test_b4_a_late_refund_does_not_add_to_a_new_topup(account):
    await account.put(credits_topup=_topup(20, _later().isoformat()))
    ledger = ai_usage.start_ledger()
    await _call(account.uid, 20)
    await account.put(**{"credits_topup.expires_at": _later(-1).isoformat()})
    await limits.add_topup(str(account.uid), 100 * ONE)
    await ai_usage.refund_ai_usage(str(account.uid), ledger)
    assert limits.topup_remaining(await account.doc()) == 100 * ONE


@pytest.mark.anyio
async def test_b4_credits_that_had_not_ended_still_come_back_after_a_topup(account):
    await account.put(credits_topup=_topup(20, _later().isoformat()))
    ledger = ai_usage.start_ledger()
    await _call(account.uid, 20)
    await limits.add_topup(str(account.uid), 100 * ONE)
    await ai_usage.refund_ai_usage(str(account.uid), ledger)
    assert limits.topup_remaining(await account.doc()) == 120 * ONE


@pytest.mark.anyio
async def test_a_topup_and_a_refund_at_the_same_moment_both_count(account):
    for i in range(150):
        until = _later().isoformat() if i % 2 else None
        await account.put(credits_topup=_topup(20, until))
        ledger = ai_usage.start_ledger()
        await _call(account.uid, 20)
        both = [
            limits.add_topup(str(account.uid), 100 * ONE),
            ai_usage.refund_ai_usage(str(account.uid), ledger),
        ]
        await asyncio.gather(*(both if i % 3 else reversed(both)))
        assert limits.topup_remaining(await account.doc()) == 120 * ONE, i


@pytest.mark.anyio
async def test_b11_two_topups_at_once_on_a_finished_bucket_both_count(account):
    for _ in range(20):
        await account.put(credits_topup=_topup(20, _later().isoformat(), used=20))
        await asyncio.gather(
            *[limits.add_topup(str(account.uid), 100 * ONE) for _ in range(2)]
        )
        assert limits.topup_remaining(await account.doc()) == 200 * ONE


@pytest.mark.anyio
async def test_b5_a_refund_after_midnight_leaves_the_new_day_alone(account):
    await account.put(**{"usage.ai_daily.total_tokens": 0})
    ledger = ai_usage.start_ledger()
    await _call(account.uid)
    await account.put(
        **{"usage.last_reset": _later(1), "usage.ai_daily.total_tokens": 6 * ONE}
    )
    await ai_usage.refund_ai_usage(str(account.uid), ledger)
    assert (await account.doc())["usage"]["ai_daily"]["total_tokens"] == 6 * ONE


@pytest.mark.anyio
async def test_b6_parallel_refunds_never_push_a_counter_below_zero(account):
    await account.put(**{"usage.ai_daily.total_tokens": 0})
    ledgers = []
    for _ in range(4):
        ledgers.append(ai_usage.start_ledger())
        await _call(account.uid, 5)
    await account.put(
        **{
            "usage.ai_daily.total_tokens": 5 * ONE,
            "usage.ai_month.total_tokens": 5 * ONE,
        }
    )
    await asyncio.gather(
        *[ai_usage.refund_ai_usage(str(account.uid), x) for x in ledgers]
    )
    usage = (await account.doc())["usage"]
    assert usage["ai_daily"]["total_tokens"] == 0
    assert usage["ai_month"]["total_tokens"] == 0


# ── B8: one daily allowance per calendar date ────────────────


def _clock(monkeypatch, at: datetime):
    monkeypatch.setattr(user_time, "datetime", SimpleNamespace(now=lambda tz=None: at))


async def _new_day_at(account, zone: str) -> bool:
    """Use everything, move to `zone`, and say whether that gave a fresh day."""
    await account.put(
        **{
            "timezone": zone,
            "usage.ai_daily.total_tokens": ONE,
            "usage.searches": 3,
        }
    )
    usage = (await limits._reset_if_new_day(await account.doc()))["usage"]
    fresh_credits = usage["ai_daily"]["total_tokens"] == 0
    assert fresh_credits == (usage["searches"] == 0)  # searches follow the same day
    return fresh_credits


@pytest.mark.anyio
@pytest.mark.parametrize(
    "stored",
    [
        datetime(2026, 3, 10, tzinfo=timezone.utc),  # written by the old code too
        datetime(2026, 3, 9, 15, tzinfo=timezone.utc),  # old code, Tokyo midnight
    ],
)
async def test_b8_changing_the_time_zone_never_gives_a_date_twice(
    account, monkeypatch, stored
):
    _clock(monkeypatch, datetime(2026, 3, 10, 14, tzinfo=timezone.utc))
    await account.put(**{"usage.last_reset": stored})
    zones = [
        "America/New_York",  # still the 10th, with a later midnight
        "Pacific/Midway",
        "Pacific/Kiritimati",  # already the 11th: tomorrow's allowance, once
        "Pacific/Midway",
        "Asia/Tokyo",
        "Europe/London",
        "Pacific/Kiritimati",
    ]
    fresh = [z for z in zones if await _new_day_at(account, z)]
    assert fresh == ["Pacific/Kiritimati"]


@pytest.mark.anyio
async def test_b8_the_next_date_still_gives_a_new_day(account, monkeypatch):
    await account.put(
        **{"usage.last_reset": datetime(2026, 3, 10, tzinfo=timezone.utc)}
    )
    _clock(monkeypatch, datetime(2026, 3, 11, 0, 5, tzinfo=timezone.utc))
    assert await _new_day_at(account, "UTC")


async def _hours_to_next(account, monkeypatch, start: datetime) -> int:
    """Use everything at `start`, then ask every hour until a fresh allowance comes."""
    await account.put(**{"usage.ai_daily.total_tokens": ONE})
    for hour in range(1, 72):
        _clock(monkeypatch, start + timedelta(hours=hour))
        usage = (await limits._reset_if_new_day(await account.doc()))["usage"]
        if usage["ai_daily"]["total_tokens"] == 0:
            return hour
    return 72


@pytest.mark.anyio
@pytest.mark.parametrize(
    "zone, evening_utc, hours",
    [
        ("America/Los_Angeles", 2, 6),  # 18:00 there
        ("America/New_York", 1, 4),  # 20:00 there
        ("Asia/Kolkata", 12, 7),  # 17:30 there, so midnight is 6.5 hours away
    ],
)
async def test_a_new_user_gets_the_next_allowance_at_their_own_midnight(
    account, monkeypatch, zone, evening_utc, hours
):
    from routes import auth

    monkeypatch.setattr(auth, "enforce_rate_limit", lambda *a, **k: None)
    app = FastAPI()
    app.include_router(auth.router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as c:
        body = {"name": "New", "email": "new@example.com", "password": "long-enough-1"}
        r = await c.post("/auth/register", json={**body, "timezone": zone})
    assert r.status_code == 201, r.text
    account.uid = (await account.db.users.find_one({"email": "new@example.com"}))["_id"]

    async def doc():
        return await account.db.users.find_one({"_id": account.uid})

    async def put(**fields):
        await account.db.users.update_one({"_id": account.uid}, {"$set": fields})

    account.doc, account.put = doc, put
    start = datetime(2026, 12, 31, evening_utc, tzinfo=timezone.utc)
    _clock(monkeypatch, start)
    async with limits.credit_hold(await doc(), "cv_parse") as hold:  # the first CV
        assert hold.ok
    assert await _hours_to_next(account, monkeypatch, start) == hours


@pytest.mark.anyio
async def test_a_wrong_time_zone_at_sign_up_does_not_stop_it(account, monkeypatch):
    from routes import auth

    monkeypatch.setattr(auth, "enforce_rate_limit", lambda *a, **k: None)
    app = FastAPI()
    app.include_router(auth.router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as c:
        for i, extra in enumerate([{"timezone": "Mars/Base"}, {}]):
            body = {
                "name": "New",
                "email": f"n{i}@example.com",
                "password": "long-1234",
            }
            assert (
                await c.post("/auth/register", json=body | extra)
            ).status_code == 201
    async for u in account.db.users.find({"email": {"$regex": "^n"}}):
        assert not u.get("timezone")


@pytest.mark.anyio
@pytest.mark.parametrize(
    "before, after",
    [
        ("Asia/Tokyo", "America/Los_Angeles"),
        ("Europe/London", "America/New_York"),
        ("Pacific/Kiritimati", "Pacific/Midway"),
        ("", "America/Los_Angeles"),  # no zone was stored at the first allowance
    ],
)
async def test_a_traveller_never_waits_more_than_24_hours(
    account, monkeypatch, before, after
):
    start = user_time.user_day_start_utc(
        {"timezone": before}, datetime(2026, 3, 11, 12, tzinfo=timezone.utc)
    ) + timedelta(minutes=30)
    _clock(monkeypatch, start)
    await account.put(
        timezone=before,
        **{"usage.last_reset": datetime(2026, 3, 1, tzinfo=timezone.utc)},
    )
    await limits._reset_if_new_day(await account.doc())
    await account.put(timezone=after)
    for _ in range(3):  # and it stays so on the days after
        hours = await _hours_to_next(account, monkeypatch, start)
        assert hours <= 24
        start += timedelta(hours=hours)


@pytest.mark.anyio
async def test_changing_zones_all_the_time_gives_one_allowance_a_day(
    account, monkeypatch
):
    # West first: it gets the 24-hour one just before the east starts a new date.
    zones = ["Pacific/Midway", "America/New_York", "Asia/Tokyo", "Pacific/Kiritimati"]
    start = datetime(2026, 3, 10, 9, 30, tzinfo=timezone.utc)
    await account.put(**{"usage.last_reset": start - timedelta(days=3)})
    given, days = 0, 10
    for hour in range(days * 24):
        _clock(monkeypatch, start + timedelta(hours=hour))
        for zone in zones:
            given += await _new_day_at(account, zone)
    # The first one, one for each day, and tomorrow's once, early.
    assert given <= days + 2


# ── B34, B36: the admin's grant forms ────────────────────────


@pytest.fixture
async def admin(account):
    boss = {"_id": ObjectId(), "email": "boss@example.com"}
    await account.db.users.insert_one(boss)
    app = FastAPI()
    app.include_router(admin_routes.router, prefix="/adm")
    app.dependency_overrides[get_current_user] = lambda: boss
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as c:
        yield c


GRANT = {"credits": 50, "paid_usd": 5, "key": "form-opened-once"}


@pytest.mark.anyio
async def test_b34_a_double_click_adds_credits_and_the_payment_once(account, admin):
    url = f"/adm/users/{account.uid}/credits"
    both = await asyncio.gather(*[admin.post(url, json=GRANT) for _ in range(2)])
    assert any(r.status_code == 200 for r in both)
    again = await admin.post(url, json=GRANT)
    assert again.status_code == 200
    assert limits.topup_remaining(await account.doc()) == 50 * ONE
    assert await account.db.customer_payments.count_documents({}) == 1
    other = await admin.post(url, json={**GRANT, "key": "form-opened-twice"})
    assert other.status_code == 200
    assert limits.topup_remaining(await account.doc()) == 100 * ONE


@pytest.mark.anyio
async def test_b34_a_grant_that_failed_can_be_sent_again(account, admin, monkeypatch):
    real = limits.add_topup

    async def down(*a, **k):
        raise ConnectionError("database went away")

    monkeypatch.setattr(limits, "add_topup", down)
    url = f"/adm/users/{account.uid}/credits"
    with pytest.raises(ConnectionError):
        await admin.post(url, json=GRANT)
    monkeypatch.setattr(limits, "add_topup", real)
    assert (await admin.post(url, json=GRANT)).status_code == 200
    assert limits.topup_remaining(await account.doc()) == 50 * ONE


@pytest.mark.anyio
async def test_b34_a_plan_sent_twice_records_one_payment(account, admin):
    plan = await admin.post(
        "/adm/plans",
        json={"name": "Plus", "daily_credits": 5, "monthly_credits": 9, "searches": 8},
    )
    body = {
        "plan_id": plan.json()["id"],
        "days": 30,
        "paid_usd": 5,
        "key": "form-opened-once",
    }
    url = f"/adm/users/{account.uid}/plan"
    first = await admin.put(url, json=body)
    second = await admin.put(url, json=body)
    assert first.status_code == second.status_code == 200
    assert await account.db.customer_payments.count_documents({}) == 1


def _once_broken(monkeypatch, module, name):
    """`name` fails until the returned function is called."""
    real = getattr(module, name)

    async def down(*a, **k):
        raise ConnectionError("database went away")

    monkeypatch.setattr(module, name, down)
    return lambda: monkeypatch.setattr(module, name, real)


async def _send(call) -> int:
    try:
        return (await call()).status_code
    except ConnectionError:
        return 500


@pytest.mark.anyio
async def test_credits_added_before_an_error_are_not_added_again(
    account, admin, monkeypatch
):
    repair = _once_broken(monkeypatch, limits, "get_user_usage")
    url = f"/adm/users/{account.uid}/credits"
    await _send(lambda: admin.post(url, json=GRANT))
    repair()
    assert (await admin.post(url, json=GRANT)).status_code == 200
    assert limits.topup_remaining(await account.doc()) == 50 * ONE
    assert await account.db.customer_payments.count_documents({}) == 1


@pytest.mark.anyio
async def test_credits_added_but_the_answer_was_lost_are_not_added_again(
    account, admin, monkeypatch
):
    users = type(account.db.users)
    real = users.update_one

    async def lost(self, *a, **k):
        res = await real(self, *a, **k)
        if self.name == "users":
            raise ConnectionError("answer lost")
        return res

    monkeypatch.setattr(users, "update_one", lost)
    url = f"/adm/users/{account.uid}/credits"
    await _send(lambda: admin.post(url, json=GRANT))
    monkeypatch.setattr(users, "update_one", real)
    assert (await admin.post(url, json=GRANT)).status_code == 200
    assert limits.topup_remaining(await account.doc()) == 50 * ONE


@pytest.fixture
async def forms(account, admin, monkeypatch):
    """Every form that records a payment: (send(**changes), what the user has now)."""
    mails = []

    async def deliver(to, subject, text):
        mails.append(text)
        return 1

    monkeypatch.setattr(admin_routes, "_deliver", deliver)
    plan = await admin.post(
        "/adm/plans",
        json={"name": "Plus", "daily_credits": 5, "monthly_credits": 9, "searches": 8},
    )
    msg = await account.db.support_messages.insert_one(
        {"user_id": str(account.uid), "email": "riley@example.com", "status": "open"}
    )
    user = f"/adm/users/{account.uid}"
    of_plan = {k: GRANT[k] for k in ("paid_usd", "key")} | {
        "plan_id": plan.json()["id"],
        "days": 30,
    }
    return {
        "credits": lambda **c: admin.post(f"{user}/credits", json=GRANT | c),
        "plan": lambda **c: admin.put(f"{user}/plan", json=of_plan | c),
        "inbox": lambda **c: admin.post(
            f"/adm/inbox/{msg.inserted_id}/grant", json=GRANT | c
        ),
        "mails": mails,
    }


@pytest.mark.anyio
@pytest.mark.parametrize("form", ["credits", "plan", "inbox"])
async def test_a_retry_records_the_payment_that_failed(
    account, forms, monkeypatch, form
):
    from services import earnings

    send = forms[form]
    repair = _once_broken(monkeypatch, earnings, "record_payment")
    assert await _send(send) == 500
    assert forms["mails"] == []
    repair()
    # Other values are refused: the first ones may be saved already.
    changed = await send(**({"days": 60} if form == "plan" else {"credits": 80}))
    assert changed.status_code == 409 and "other values" in changed.json()["detail"]
    assert (await send(paid_usd=9)).status_code == 409
    assert forms["mails"] == []
    for _ in range(2):
        assert (await send()).status_code == 200
    paid = await account.db.customer_payments.find().to_list(None)
    assert [p["paid_usd"] for p in paid] == [5]
    if form != "plan":
        assert limits.topup_remaining(await account.doc()) == 50 * ONE
    if form == "inbox":
        assert len(forms["mails"]) == 1 and "50 AI credits" in forms["mails"][0]


@pytest.mark.anyio
async def test_an_email_sent_later_never_names_another_amount(
    account, forms, monkeypatch
):
    async def no_mail(*a):
        return 0

    works = admin_routes._deliver
    monkeypatch.setattr(admin_routes, "_deliver", no_mail)
    assert (await forms["inbox"]()).json() == {"email_sent": False}
    monkeypatch.setattr(admin_routes, "_deliver", works)
    assert (await forms["inbox"](credits=80)).status_code == 409
    assert forms["mails"] == []
    assert (await forms["inbox"]()).json() == {"email_sent": True}
    assert "50 AI credits" in forms["mails"][0]


@pytest.mark.anyio
@pytest.mark.parametrize("form", ["credits", "inbox"])
async def test_a_grant_cut_off_by_a_crash_says_to_check_the_balance(
    account, forms, form
):
    sent = {"credits": 50, "months": None, "paid_usd": 5.0}
    await account.db.credit_grants.insert_one(
        {"_id": f"topup:{account.uid}:{GRANT['key']}", "added": False, "sent": sent}
    )
    r = await forms[form]()
    assert r.status_code == 409
    assert "Check the user's balance first" in r.json()["detail"]
    assert limits.topup_remaining(await account.doc()) == 0
    assert forms["mails"] == []


@pytest.mark.anyio
async def test_b36_a_grant_for_a_missing_user_is_refused(account, admin):
    r = await admin.post(f"/adm/users/{ObjectId()}/credits", json=GRANT)
    assert r.status_code == 404
    assert await account.db.customer_payments.count_documents({}) == 0


# ── a free CV (offer) through the real route ─────────────────


@pytest.fixture
async def free_cv(account, monkeypatch):
    """No balance at all, one free CV, and a rated job. The real pack graph, a fake model."""
    import services.apply_pack as ap
    from services.apply_pack_graph import _HumanizerPass
    from tests import redteam_fake
    from tests.test_apply_pack_graph import _critique, _draft

    redteam_fake.install(monkeypatch)
    draft = _draft()

    def reply(schema, system, human):
        if schema is ap.ApplyPackDraft:
            return draft
        if schema is ap.ATSCritique:
            return _critique()
        if schema is _HumanizerPass:
            return _HumanizerPass(
                tailored_summary=draft.tailored_summary,
                tailored_experience=draft.tailored_experience,
                cover_letter=draft.cover_letter,
            )
        return None

    monkeypatch.setattr(redteam_fake.Fake, "reply", staticmethod(reply))
    me = str(account.uid)
    await account.put(
        promo_packs={"o1": {"left": 1, "expires_at": _later()}},
        cv={
            "raw_text": "Fictional Labs, FastAPI, 2M requests per day",
            "structured": {"name": "Riley"},
        },
    )
    job = await account.db.jobs.insert_one(
        {
            "crawled_by": me,
            "title": "Backend Engineer",
            "company": "Acme",
            "url": "https://x.test/1",
            "full_text": "Backend engineer. Python and FastAPI. " * 40,
            "ratings": {me: {"score": 8, "verdict": "ok", "gaps": []}},
        }
    )
    app = FastAPI()
    app.include_router(jobs_routes.router)
    app.dependency_overrides[get_current_user] = account.doc

    async def build():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://t"
        ) as c:
            return await c.get(f"/jobs/{job.inserted_id}/apply-pack")

    async def left():
        return (await account.doc())["promo_packs"]["o1"]["left"]

    return SimpleNamespace(build=build, left=left, account=account)


@pytest.mark.anyio
async def test_free_cv_costs_no_credits_on_any_model_call(free_cv):
    r = await free_cv.build()
    assert "event: done" in r.text, r.text
    rows = await free_cv.account.db.ai_usage_log.find().to_list(None)
    assert len(rows) >= 3
    assert [r["credits_charged"] for r in rows] == [0] * len(rows)
    usage = (await free_cv.account.doc())["usage"]
    assert usage["ai_daily"]["total_tokens"] == ONE  # as before the build
    assert usage.get("ai_month", {}).get("total_tokens", 0) == 0
    assert await free_cv.left() == 0


@pytest.mark.anyio
@pytest.mark.parametrize("error", [RuntimeError, asyncio.CancelledError])
async def test_free_cv_comes_back_when_the_build_stops(free_cv, monkeypatch, error):
    async def stops(*a, **k):
        raise error()
        yield

    monkeypatch.setattr(jobs_routes, "generate_apply_pack_stream", stops)
    await free_cv.build()
    for _ in range(100):  # the build task finishes its cleanup after the response
        if not jobs_routes._apply_pack_tasks:
            break
        await asyncio.sleep(0.01)
    assert await free_cv.left() == 1


@pytest.mark.anyio
async def test_free_cv_comes_back_when_the_build_never_starts(free_cv, monkeypatch):
    async def down(*a, **k):
        raise ConnectionError("database went away")

    monkeypatch.setattr(jobs_routes, "get_remaining_apply_packs", down)
    with pytest.raises(ConnectionError):
        await free_cv.build()
    assert await free_cv.left() == 1


@pytest.mark.anyio
async def test_a_normal_credit_hold_is_released_after_an_early_error(
    free_cv, monkeypatch
):
    account = free_cv.account
    await account.put(promo_packs={}, credits_topup=_topup(1000))
    held = []

    async def down(user):
        held.extend((await account.doc())["credit_holds"])
        raise ConnectionError("database went away")

    monkeypatch.setattr(jobs_routes, "check_and_increment_apply_pack", down)
    with pytest.raises(ConnectionError):
        await free_cv.build()
    assert len(held) == 1
    assert (await account.doc())["credit_holds"] == []


# ── a restart in the middle of a build ───────────────────────

SERVER = """
import asyncio, sys, dotenv
dotenv.load_dotenv = lambda *a, **k: None
from config import settings
settings.mongo_db, settings.jwt_secret = sys.argv[1], "x1" * 32
settings.admin_email, settings.credits_only = "boss@example.com", True
import main, uvicorn
from bson import ObjectId
from database import get_database
from deps import get_current_user
from routes import jobs
from services import ai_usage, model_health
main.start_scheduler = main.shutdown_scheduler = lambda: None
model_health.start_background_check = lambda: None
uid = ObjectId(sys.argv[2])

async def me():
    return await get_database().users.find_one({"_id": uid})

async def build(*a, **k):
    await ai_usage.record_ai_usage(
        str(uid), operation="apply_pack", provider="p", model="m", prompt_tokens=3000
    )
    print("BUILDING", flush=True)
    await asyncio.sleep(600)
    yield

main.app.dependency_overrides[get_current_user] = me
jobs.generate_apply_pack_stream = build
uvicorn.run(main.app, port=int(sys.argv[3]), log_level="warning")
"""


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["free CV", "credits"])
@pytest.mark.parametrize("sig", ["SIGINT", "SIGTERM"])
async def test_a_restart_gives_back_what_a_stopped_build_took(free_cv, sig, kind):
    """The real app in its own process, stopped while a browser waits for the CV."""
    account = free_cv.account
    if kind == "credits":
        await account.put(promo_packs={}, credits_topup=_topup(1000))
    job = await account.db.jobs.find_one({})
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = await asyncio.create_subprocess_exec(
        *(sys.executable, "-c", SERVER, account.db.name, str(account.uid), str(port)),
        cwd=Path(__file__).parents[1],
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    log = []
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as c:
            for _ in range(200):
                try:
                    await c.get("/health")
                    break
                except httpx.TransportError:
                    await asyncio.sleep(0.1)
            page = asyncio.create_task(
                c.get(f"/jobs/{job['_id']}/apply-pack", timeout=30)
            )
            async with asyncio.timeout(20):
                while b"BUILDING" not in (log or [b""])[-1]:
                    log.append(await server.stdout.readline())
                    assert log[-1], b"".join(log).decode()
            server.send_signal(getattr(signal, sig))
            rest, _ = await asyncio.wait_for(server.communicate(), 10)
            assert "Nothing was charged" in (await page).text
    finally:
        if server.returncode is None:
            server.kill()
            await server.wait()
    user = await account.doc()
    if kind == "free CV":
        assert user["promo_packs"]["o1"]["left"] == 1, rest.decode()
    else:
        rows = await account.db.ai_usage_log.find().to_list(None)
        assert [r["topup_charged"] for r in rows] == [3 * ONE]  # it was charged
        assert limits.topup_remaining(user) == 1000 * ONE, rest.decode()
        assert user["credit_holds"] == []
