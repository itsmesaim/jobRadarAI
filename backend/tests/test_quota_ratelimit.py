"""AI token quota (daily + monthly) and the in-memory per-IP rate limiter.
Already covered elsewhere: login 10/min + register 5/min (test_auth, test_account),
token cap blocking search/apply pack (test_limits)."""

from datetime import datetime, timedelta, timezone

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI, HTTPException
from starlette.requests import Request

from config import settings
from core import rate_limit
from deps import get_current_user
from routes import jobs as jobs_routes
from services import limits

LATER_TODAY = datetime.now(timezone.utc) + timedelta(hours=1)  # "already reset today"


@pytest.fixture
def caps(monkeypatch):
    monkeypatch.setattr(settings, "admin_email", "admin@example.com")
    monkeypatch.setattr(settings, "free_daily_token_limit", 1000)
    monkeypatch.setattr(settings, "free_monthly_token_limit", 5000)


async def _user(db, **usage):
    doc = {
        "_id": ObjectId(),
        "email": "tester@example.com",
        "usage": {"last_reset": LATER_TODAY, **usage},
    }
    await db.users.insert_one(doc)
    return doc


# ── token quota ─────────────────────────────────────────────────────────────


@pytest.mark.anyio
async def test_daily_token_cap(mongo_db, caps):
    under = await _user(mongo_db, ai_daily={"total_tokens": 999})
    assert (await limits.check_ai_token_quota(under))[0] is True
    at = await _user(mongo_db, ai_daily={"total_tokens": 1000})
    ok, msg = await limits.check_ai_token_quota(at)
    assert not ok and "AI credits today" in msg


@pytest.mark.anyio
async def test_monthly_token_cap_and_rollover(mongo_db, caps):
    full = await _user(
        mongo_db, ai_month={"month": limits._current_month_key(), "total_tokens": 5000}
    )
    ok, msg = await limits.check_ai_token_quota(full)
    assert not ok and "AI credits this month" in msg
    last_month = await _user(
        mongo_db, ai_month={"month": "1999-01", "total_tokens": 10**9}
    )
    assert (await limits.check_ai_token_quota(last_month))[0] is True


@pytest.mark.anyio
async def test_yesterdays_tokens_do_not_count(mongo_db, caps):
    u = await _user(mongo_db, ai_daily={"total_tokens": 10**6})
    await mongo_db.users.update_one(
        {"_id": u["_id"]},
        {"$set": {"usage.last_reset": datetime.now(timezone.utc) - timedelta(days=2)}},
    )
    assert (await limits.check_ai_token_quota(u))[0] is True


@pytest.mark.anyio
async def test_zero_limit_means_unlimited_and_override_wins(
    mongo_db, caps, monkeypatch
):
    monkeypatch.setattr(settings, "free_daily_token_limit", 0)
    u = await _user(mongo_db, ai_daily={"total_tokens": 10**9})
    assert (await limits.check_ai_token_quota(u))[0] is True
    capped = await _user(mongo_db, ai_daily={"total_tokens": 50})
    await mongo_db.users.update_one(
        {"_id": capped["_id"]}, {"$set": {"admin_overrides.daily_token_limit": 50}}
    )
    assert (await limits.check_ai_token_quota(capped))[0] is False


@pytest.mark.anyio
async def test_quota_view_remaining(mongo_db, caps):
    u = await _user(
        mongo_db,
        ai_daily={"total_tokens": 400},
        ai_month={"month": limits._current_month_key(), "total_tokens": 4900},
    )
    q = await limits.get_ai_token_quota(u)
    assert q["daily_tokens_remaining"] == 600 and q["monthly_tokens_remaining"] == 100
    assert q["unlimited"] is False


@pytest.mark.anyio
async def test_chat_returns_429_and_skips_llm_when_tokens_exhausted(
    mongo_db, caps, monkeypatch
):
    import services.job_chat as jc

    called = []

    async def spy(**kw):
        called.append(kw)
        return {"reply": "x"}

    monkeypatch.setattr(jc, "reply_to_job_chat", spy)
    rate_limit._hits.clear()
    u = await _user(mongo_db, ai_daily={"total_tokens": 1000})
    uid = str(u["_id"])
    job = await mongo_db.jobs.insert_one(
        {"crawled_by": uid, "title": "J", "full_text": "x"}
    )

    app = FastAPI()
    app.include_router(jobs_routes.router)
    app.dependency_overrides[get_current_user] = lambda: u
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as c:
        r = await c.post(
            f"/jobs/{job.inserted_id}/chat", json={"message": "why is my score low?"}
        )
        free = await c.post(f"/jobs/{job.inserted_id}/chat", json={"message": "hello"})
    assert r.status_code == 429 and "AI credits" in r.json()["detail"]
    assert called == []
    assert free.status_code == 200  # greetings are local and free, never blocked


# ── rate limiter ────────────────────────────────────────────────────────────


def _req(peer: str, xff: str | None = None) -> Request:
    headers = [(b"x-forwarded-for", xff.encode())] if xff else []
    return Request({"type": "http", "client": (peer, 1234), "headers": headers})


@pytest.fixture(autouse=True)
def clean_hits():
    rate_limit._hits.clear()
    yield
    rate_limit._hits.clear()


def test_limit_per_route_and_window(monkeypatch):
    t = [1000.0]
    monkeypatch.setattr(rate_limit.time, "monotonic", lambda: t[0])
    req = _req("8.8.8.8")
    for _ in range(30):
        rate_limit.enforce_rate_limit(req, "job_chat")
    with pytest.raises(HTTPException) as e:
        rate_limit.enforce_rate_limit(req, "job_chat")
    assert e.value.status_code == 429
    rate_limit.enforce_rate_limit(req, "login")  # other routes have their own bucket
    t[0] += 61  # window slides
    rate_limit.enforce_rate_limit(req, "job_chat")


def test_limits_are_per_ip():
    for _ in range(5):
        rate_limit.enforce_rate_limit(_req("8.8.8.8"), "register")
    rate_limit.enforce_rate_limit(
        _req("1.1.1.1"), "register"
    )  # different client is fine


def test_unknown_route_gets_default_limit():
    for _ in range(10):
        rate_limit.enforce_rate_limit(_req("8.8.8.8"), "something_new")
    with pytest.raises(HTTPException):
        rate_limit.enforce_rate_limit(_req("8.8.8.8"), "something_new")


def test_spoofed_forwarded_for_ignored_from_public_peer():
    assert rate_limit._client_ip(_req("8.8.8.8", "1.2.3.4")) == "8.8.8.8"
    assert rate_limit._client_ip(_req("127.0.0.1", "9.9.9.9")) == "9.9.9.9"  # nginx


@pytest.mark.parametrize(
    "xff,expected",
    [
        ("1.2.3.4, 9.9.9.9", "9.9.9.9"),  # client-sent first entry ignored
        ("1.2.3.4,9.9.9.9 ", "9.9.9.9"),
        ("2001:db8::1", "2001:db8::1"),
        ("1.2.3.4, not-an-ip", "127.0.0.1"),  # garbage: fall back to the peer
        ("", "127.0.0.1"),
    ],
)
def test_forwarded_for_takes_last_entry_from_proxy(xff, expected):
    assert rate_limit._client_ip(_req("127.0.0.1", xff)) == expected


def test_rotating_forwarded_for_cannot_bypass_login_limit():
    for i in range(11):
        # nginx appends the real client 9.9.9.9 after whatever the attacker sent
        req = _req("127.0.0.1", f"10.0.0.{i}, 9.9.9.9")
        if i == 10:
            with pytest.raises(HTTPException):
                rate_limit.enforce_rate_limit(req, "login")
        else:
            rate_limit.enforce_rate_limit(req, "login")
