"""An empty or bad free-credit value never means unlimited."""

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from config import settings
from deps import get_current_user
from routes import admin as admin_routes
from services import ai_credits, limits

BASE = {"margin_pct": 30, "credit_value_usd": 0.0005}
GOOD = {"free_daily_credits": 50, "free_monthly_credits": 500}


@pytest.fixture(autouse=True)
def _defaults(monkeypatch):
    monkeypatch.setattr(settings, "credits_only", True)
    monkeypatch.setattr(settings, "credit_tokens", 1000)
    monkeypatch.setattr(settings, "free_daily_token_limit", 100_000)
    monkeypatch.setattr(settings, "free_monthly_token_limit", 1_000_000)


@pytest.fixture
async def env(mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "admin_email", "admin@example.com")
    uid, aid = ObjectId(), ObjectId()
    await mongo_db.users.insert_many(
        [
            {"_id": uid, "email": "u@example.com"},
            {"_id": aid, "email": "admin@example.com"},
        ]
    )

    async def current():
        return await mongo_db.users.find_one({"_id": aid})

    app = FastAPI()
    app.include_router(admin_routes.router, prefix="/adm")
    app.dependency_overrides[get_current_user] = current
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as c:
        yield c, mongo_db, uid


@pytest.mark.anyio
@pytest.mark.parametrize("field", list(GOOD))
@pytest.mark.parametrize("bad", [0, None, "", -1])
async def test_api_rejects_an_empty_free_tier_and_writes_nothing(env, field, bad):
    c, db, _ = env
    r = await c.put("/adm/billing/credit-settings", json={**BASE, **GOOD})
    assert r.status_code == 200
    r = await c.put(
        "/adm/billing/credit-settings",
        json={**BASE, "margin_pct": 99, **GOOD, field: bad},
    )
    assert r.status_code == 422
    got = (await c.get("/adm/billing/credit-settings")).json()
    assert got == {**BASE, **GOOD}


@pytest.mark.anyio
@pytest.mark.parametrize("bad", [0, None, "", -5, "lots"])
async def test_a_bad_stored_value_gives_the_default_not_unlimited(env, bad):
    _, db, uid = env
    await db.ai_settings.update_one(
        {"_id": ai_credits.SETTINGS_ID},
        {"$set": {"free_daily_credits": bad, "free_monthly_credits": bad}},
        upsert=True,
    )
    q = await limits.get_ai_token_quota(await db.users.find_one({"_id": uid}))
    assert (q["daily_token_limit"], q["monthly_token_limit"]) == (100_000, 1_000_000)


@pytest.mark.anyio
@pytest.mark.parametrize("field", ["daily_token_limit", "monthly_token_limit"])
@pytest.mark.parametrize("bad", [None, "", -1])
async def test_api_rejects_an_empty_user_limit(env, field, bad):
    c, db, uid = env
    r = await c.patch(f"/adm/users/{uid}/access", json={field: bad})
    assert r.status_code == 422
    assert "admin_overrides" not in await db.users.find_one({"_id": uid})


@pytest.mark.anyio
async def test_saving_only_a_note_leaves_access_alone(env):
    c, db, uid = env
    overrides = {"full_access_until": "2026-01-01T00:00:00+00:00"}
    await db.users.update_one({"_id": uid}, {"$set": {"admin_overrides": overrides}})
    r = await c.patch(f"/adm/users/{uid}/access", json={"notes": "called them"})
    assert r.status_code == 200
    user = await db.users.find_one({"_id": uid})
    assert user["admin_overrides"] == overrides
    assert user["admin_notes"] == "called them"


@pytest.mark.parametrize("bad", ["", -1, "lots"])
def test_a_bad_stored_user_limit_gives_the_free_amount(bad):
    user = {"admin_overrides": {"daily_token_limit": bad, "monthly_token_limit": bad}}
    assert limits._get_token_limits(user, (100_000, 1_000_000)) == (100_000, 1_000_000)
