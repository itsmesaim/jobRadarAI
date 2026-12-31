"""Batch M5 of docs/FIX_CHECKLIST.md: money, accounts, privacy, email."""

import asyncio
import threading
from datetime import datetime, timezone

import httpx
import pytest
from bson import ObjectId
from fastapi import BackgroundTasks, FastAPI
from langchain_core.messages import AIMessage
from starlette.requests import Request

from config import settings
from core import rate_limit
from core.security import hash_password
from deps import get_current_user
from models.user import ForgotPasswordRequest, UserLogin
from routes import admin as admin_routes
from routes import auth, support, users
from services import (
    ai_credits,
    ai_models,
    ai_usage,
    erasure,
    job_reminders,
    limits,
    rating,
)
from tests.conftest import FakeStructuredLLM, flat_price

PW = "TestPass123!"
ADMIN = "boss@example.com"


@pytest.fixture
async def client(mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "admin_email", ADMIN)
    rate_limit._hits.clear()
    await mongo_db.users.create_index("email", unique=True)
    app = FastAPI()
    app.include_router(auth.router)
    app.include_router(users.router)
    app.include_router(support.router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        c.db = mongo_db
        yield c


async def _user(db, email="riley@example.com", **extra) -> dict:
    doc = {
        "_id": ObjectId(),
        "email": email,
        "name": "Riley Tester",
        "password_hash": hash_password(PW),
        "token_version": 1,
        "created_at": datetime.now(timezone.utc),
        **extra,
    }
    await db.users.insert_one(doc)
    return doc


# ── #101: xAI reasoning tokens ───────────────────────────────


def test_101_reasoning_tokens_outside_completion_tokens_are_counted():
    message = AIMessage(
        content="ok",
        response_metadata={
            "token_usage": {"prompt_tokens": 32, "completion_tokens": 9}
        },
        usage_metadata={
            "input_tokens": 32,
            "output_tokens": 1009,
            "total_tokens": 1041,
            "input_token_details": {"cache_read": 10},
        },
    )
    got = ai_usage.parse_token_usage(message)
    assert got["completion_tokens"] == 1009
    assert got["prompt_tokens"] == 32 and got["cached_tokens"] == 10


# ── #103: failed rating attempts are on us, two retries ──────


class _Billed(FakeStructuredLLM):
    """Every answer, usable or not, comes with the usage the provider bills for."""

    async def ainvoke(self, messages):
        out = await super().ainvoke(messages)
        out["raw"] = AIMessage(
            content="",
            response_metadata={
                "token_usage": {"prompt_tokens": 2500, "completion_tokens": 500}
            },
        )
        return out


async def _rate(mongo_db, monkeypatch, answers):
    monkeypatch.setattr(settings, "credits_only", True)
    await flat_price("p", "m")
    user = await _user(mongo_db, cv={"raw_text": "Python developer. FastAPI, MongoDB."})
    llm = _Billed(answers)

    async def pick(*_a, **_k):
        from types import SimpleNamespace

        llm.used_model = "m"
        return SimpleNamespace(llm=llm, provider="p", model="m")

    monkeypatch.setattr(rating, "pick_llm", pick)
    job = {
        "_id": ObjectId(),
        "title": "Backend Engineer",
        "company": "Acme",
        "full_text": "We need a Python developer with FastAPI and MongoDB. " * 20,
    }
    result = await rating.rate_job_for_user(job, user)
    rows = await mongo_db.ai_usage_log.find({"operation": "job_rating"}).to_list(None)
    return llm, result, rows


def _good():
    return rating.JobRating(
        score=8,
        verdict="A good match.",
        matched_strengths=["Python"],
        gaps=[],
        auto_reject=False,
    )


@pytest.mark.anyio
async def test_103_only_the_successful_rating_attempt_is_charged(mongo_db, monkeypatch):
    llm, result, rows = await _rate(mongo_db, monkeypatch, [None, None, _good()])
    assert len(llm.calls) == 3 and result["score"] == 8
    assert [r["credits_charged"] for r in rows] == [0, 0, 3]
    assert [r["credits_absorbed"] for r in rows] == [3, 3, 0]


@pytest.mark.anyio
async def test_103_rating_stops_after_two_retries(mongo_db, monkeypatch):
    llm, result, rows = await _rate(mongo_db, monkeypatch, [None] * 5)
    assert len(llm.calls) == 3
    assert [r["credits_charged"] for r in rows] == [0, 0, 0]


# ── #106: the chat hold uses the chat model ──────────────────


@pytest.mark.anyio
async def test_106_chat_hold_is_sized_for_the_chat_model(mongo_db, monkeypatch):
    async def chosen(_user, purpose):
        return ("p", "big" if purpose == "job_chat" else "small")

    async def estimate(_op, _provider, model):
        return {"credits": 178 if model == "big" else 1}

    monkeypatch.setattr(ai_models, "chosen_model", chosen)
    monkeypatch.setattr(ai_credits, "estimate_credits", estimate)
    one = settings.credit_tokens
    assert await limits._hold_size({}, "chat") == (178 * one, 1)
    assert await limits._hold_size({}, "rating") == (one, 1)


# ── #108: passwords over 72 bytes ────────────────────────────


@pytest.mark.anyio
@pytest.mark.parametrize("long", ["a" * 73, "é" * 40])
async def test_108_a_long_password_is_refused_with_a_reason(client, long):
    r = await client.post(
        "/auth/register",
        json={"name": "Riley", "email": "long@example.com", "password": long},
    )
    assert r.status_code == 422 and "72 bytes" in r.text

    user = await _user(client.db)
    token = auth.create_password_reset_token(str(user["_id"]), 1)
    r = await client.post(
        "/auth/reset-password", json={"token": token, "new_password": long}
    )
    assert r.status_code == 422

    bearer = auth.create_access_token(str(user["_id"]), token_version=1)
    r = await client.post(
        "/auth/change-password",
        headers={"Authorization": f"Bearer {bearer}"},
        json={"current_password": PW, "new_password": long},
    )
    assert r.status_code == 422


# ── #109: mail off the event loop, no hint who has an account ─


def _sender(seen: list):
    def send(**kw):
        seen.append(threading.current_thread() is threading.main_thread())

    return send


@pytest.mark.anyio
async def test_109_forgot_password_sends_after_the_answer_and_off_the_loop(
    client, monkeypatch
):
    on_loop: list[bool] = []
    monkeypatch.setattr(auth, "smtp_configured", lambda: True)
    monkeypatch.setattr(auth, "send_password_reset_email", _sender(on_loop))
    await _user(client.db)
    later = BackgroundTasks()
    request = Request({"type": "http", "headers": [], "client": ("1.2.3.4", 1)})
    await auth.forgot_password(
        ForgotPasswordRequest(email="riley@example.com"), request, later
    )
    assert on_loop == []  # a known email answers as fast as an unknown one
    await later()
    assert on_loop == [False]


@pytest.mark.anyio
async def test_109_login_checks_a_password_for_an_unknown_email_too(
    client, monkeypatch
):
    checked = []
    real = auth.verify_password
    monkeypatch.setattr(
        auth, "verify_password", lambda p, h: checked.append(h) or real(p, h)
    )
    with pytest.raises(Exception):
        await auth.login(
            UserLogin(email="nobody@example.com", password=PW),
            Request({"type": "http", "headers": [], "client": ("1.2.3.5", 1)}),
        )
    assert len(checked) == 1


@pytest.mark.anyio
async def test_109_reminder_mail_does_not_block_the_loop(mongo_db, monkeypatch):
    on_loop: list[bool] = []
    monkeypatch.setattr(job_reminders, "smtp_configured", lambda: True)
    monkeypatch.setattr(job_reminders, "send_apply_reminder_email", _sender(on_loop))
    user = await _user(mongo_db, cv={})
    await _good_jobs(mongo_db, str(user["_id"]))
    await job_reminders._try_send_reminder_for_user(user)
    assert on_loop == [False]


@pytest.mark.anyio
async def test_109_model_request_mail_does_not_block_the_loop(client, monkeypatch):
    on_loop: list[bool] = []
    monkeypatch.setattr(users, "smtp_configured", lambda: True)
    monkeypatch.setattr(users, "send_model_request_admin_email", _sender(on_loop))
    user = await _user(client.db)
    bearer = auth.create_access_token(str(user["_id"]), token_version=1)
    r = await client.post(
        "/users/rating-model-request",
        headers={"Authorization": f"Bearer {bearer}"},
        json={"purpose": "rating", "requested_model": "some-model"},
    )
    assert r.status_code == 200, r.text
    assert on_loop == [False]


@pytest.mark.anyio
async def test_109_model_granted_mail_does_not_block_the_loop(mongo_db, monkeypatch):
    on_loop: list[bool] = []
    monkeypatch.setattr(settings, "admin_email", ADMIN)
    monkeypatch.setattr(admin_routes, "smtp_configured", lambda: True)
    monkeypatch.setattr(admin_routes, "send_model_granted_email", _sender(on_loop))
    user = await _user(mongo_db)
    await admin_routes.override_user_model(
        str(user["_id"]),
        admin_routes.UserModelOverride(purpose="rating", provider="openai", model="m"),
        user={"_id": ObjectId(), "email": ADMIN},
    )
    assert on_loop == [False]


# ── #110: the admin account cannot be claimed ────────────────


@pytest.mark.anyio
async def test_110_nobody_can_register_the_admin_email(client):
    r = await client.post(
        "/auth/register",
        json={"name": "Mallory", "email": "BOSS@example.com", "password": PW},
    )
    assert r.status_code == 409
    assert await client.db.users.count_documents({}) == 0


@pytest.mark.anyio
async def test_110_the_admin_cannot_delete_their_own_account(client):
    admin = await _user(client.db, ADMIN, mfa={"enabled": True})
    bearer = auth.create_access_token(str(admin["_id"]), token_version=1)
    r = await client.request(
        "DELETE",
        "/users/account",
        headers={"Authorization": f"Bearer {bearer}"},
        json={"password": PW},
    )
    assert r.status_code == 400
    assert await client.db.users.count_documents({"email": ADMIN}) == 1


@pytest.mark.anyio
async def test_110_the_script_creates_the_admin_once(client):
    from scripts.create_admin import create_admin

    assert await create_admin(client.db, ADMIN, "Boss", PW) is True
    assert await create_admin(client.db, ADMIN, "Boss", "OtherPass123!") is False
    r = await client.post("/auth/login", json={"email": ADMIN, "password": PW})
    assert r.status_code == 200


# ── #111: deleting an account removes name, email, searches ──


async def _traces(db, user):
    uid = str(user["_id"])
    await db.search_requests.insert_one(
        {"user_id": uid, "query": "python", "at": datetime.now(timezone.utc)}
    )
    await db.customer_payments.insert_one(
        {
            "user_id": uid,
            "email": user["email"],
            "name": user["name"],
            "paid_usd": 5.0,
            "credits": 100,
            "note": "bank transfer from Riley",
            "at": datetime.now(timezone.utc),
        }
    )
    await db.admin_log.insert_many(
        [
            {"action": "user_model", "detail": f"{user['email']}: rating p/m"},
            {"action": "other", "detail": f"not-{user['email']}: kept"},
            {"action": "other", "detail": f"{user['email']}.au: kept"},
        ]
    )


async def _assert_scrubbed(db, user):
    uid = str(user["_id"])
    assert await db.search_requests.count_documents({"user_id": uid}) == 0
    payment = await db.customer_payments.find_one({"user_id": uid})
    assert (payment["paid_usd"], payment["credits"]) == (5.0, 100)
    assert payment["email"] == payment["name"] == payment["note"] == ""
    details = [r["detail"] async for r in db.admin_log.find()]
    assert f"{uid}: rating p/m" in details
    assert f"not-{user['email']}: kept" in details  # another address
    assert f"{user['email']}.au: kept" in details


@pytest.mark.anyio
async def test_111_erasing_an_account_leaves_payments_under_the_id_only(mongo_db):
    user = await _user(mongo_db)
    await _traces(mongo_db, user)
    await erasure.erase_user_data(mongo_db, str(user["_id"]))
    await _assert_scrubbed(mongo_db, user)


@pytest.mark.anyio
async def test_111_the_script_cleans_up_accounts_deleted_before(mongo_db):
    from scripts.erase_leftovers import erase_leftovers

    gone = {"_id": ObjectId(), "email": "gone@example.com", "name": "Gone Person"}
    await _traces(mongo_db, gone)
    await mongo_db.admin_log.insert_one(
        {"action": "delete_user", "detail": f"{gone['email']}: {{'user': 1}}"}
    )
    stays = await _user(mongo_db, "stays@example.com")
    await mongo_db.search_requests.insert_one({"user_id": str(stays["_id"])})

    assert await erase_leftovers(mongo_db, apply=False) == 1
    assert await mongo_db.search_requests.count_documents({}) == 2  # dry run

    assert await erase_leftovers(mongo_db, apply=True) == 1
    await _assert_scrubbed(mongo_db, gone)
    assert await mongo_db.search_requests.count_documents({}) == 1
    assert await erase_leftovers(mongo_db, apply=True) == 0


# ── #120 and #121: reminder emails ───────────────────────────


async def _good_jobs(db, uid):
    for n in range(settings.job_reminder_min_jobs + 1):
        await db.jobs.insert_one(
            {
                "crawled_by": uid,
                "title": f"Job {n}",
                "url": "https://jobs.example.com/x",
                "ratings": {uid: {"score": 9, "rated_at": datetime.now(timezone.utc)}},
            }
        )


@pytest.mark.anyio
async def test_120_a_paused_account_gets_no_reminder(mongo_db, monkeypatch):
    sent = []
    monkeypatch.setattr(job_reminders, "smtp_configured", lambda: True)
    monkeypatch.setattr(
        job_reminders, "send_apply_reminder_email", lambda **kw: sent.append(kw)
    )
    user = await _user(mongo_db, cv={}, suspended=True)
    await _good_jobs(mongo_db, str(user["_id"]))
    out = await job_reminders._try_send_reminder_for_user(user)
    assert out["skipped"] == "paused" and sent == []


@pytest.mark.anyio
async def test_121_unsubscribe_link_in_the_job_email_switches_reminders_off(
    client, monkeypatch
):
    mails = []
    monkeypatch.setattr(settings, "frontend_url", "http://test")
    monkeypatch.setattr(job_reminders, "smtp_configured", lambda: True)
    from services import email as email_mod

    monkeypatch.setattr(email_mod, "smtp_configured", lambda: True)
    monkeypatch.setattr(email_mod, "_send_email", mails.append)
    user = await _user(client.db, cv={}, marketing_opt_in=True)
    await _good_jobs(client.db, str(user["_id"]))
    await job_reminders._try_send_reminder_for_user(user)

    text = mails[0].get_body(("plain",)).get_content()
    line = next(x for x in text.splitlines() if x.startswith("Unsubscribe: "))
    assert "Change send times: http://test/settings?section=notifications" in text
    r = await client.get(line.removeprefix("Unsubscribe: http://test/api"))
    assert r.status_code == 200 and "job reminder" in r.text
    after = await client.db.users.find_one({"_id": user["_id"]})
    assert after["email_reminders_enabled"] is False
    assert after["marketing_opt_in"] is True
