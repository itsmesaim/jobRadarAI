"""Plans set a user's daily credits. Offers add credits or a free CV for a limited time.
Neither may give more than the admin allowed."""

import asyncio
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from config import settings
from deps import get_current_user
from routes import admin as admin_routes
from routes import users as users_routes
from services import ai_usage, limits, promos

ONE = settings.credit_tokens
NOW = datetime.now(timezone.utc)


def iso(hours: float) -> str:
    return (NOW + timedelta(hours=hours)).isoformat()


@pytest.fixture
async def env(mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "admin_email", "boss@example.com")
    monkeypatch.setattr(settings, "credits_only", True)
    aid, uid = ObjectId(), ObjectId()
    await mongo_db.users.insert_many(
        [
            {"_id": aid, "email": "boss@example.com"},
            {"_id": uid, "email": "riley@example.com", "usage": {"last_reset": NOW}},
        ]
    )
    who = {"id": aid}

    async def current():
        return await mongo_db.users.find_one({"_id": who["id"]})

    app = FastAPI()
    app.include_router(admin_routes.router, prefix="/adm")
    app.include_router(users_routes.router)
    app.dependency_overrides[get_current_user] = current
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as c:
        yield c, mongo_db, who, uid


async def left(db, uid) -> dict:
    return await limits.get_ai_token_quota(await db.users.find_one({"_id": uid}))


async def new_plan(c, **over):
    body = {
        "name": "Plus",
        "daily_credits": 500,
        "monthly_credits": 9000,
        "searches": 8,
    }
    return await c.post("/adm/plans", json={**body, **over})


async def new_offer(c, **over):
    body = {
        "name": "Friday gift",
        "kind": "credits",
        "amount": 50,
        "starts_at": iso(-1),
        "ends_at": iso(4),
        "max_people": 100,
    }
    return await c.post("/adm/promos", json={**body, **over})


async def spend(uid, calls=1):
    ledger = ai_usage.start_ledger()
    for _ in range(calls):
        await ai_usage.record_ai_usage(
            str(uid), operation="chat", provider="openai", model="unpriced-model",
            prompt_tokens=20_000, completion_tokens=2_000,
        )  # fmt: skip
    return ledger


# ── plans ────────────────────────────────────────────────────────────────────
@pytest.mark.anyio
async def test_a_plan_sets_the_users_credits_and_ends_on_its_date(env):
    c, db, who, uid = env
    pid = (await new_plan(c)).json()["id"]
    r = await c.put(f"/adm/users/{uid}/plan", json={"plan_id": pid, "days": 30})
    assert r.status_code == 200
    q = await left(db, uid)
    assert (
        q["daily_token_limit"] == 500 * ONE and q["monthly_token_limit"] == 9000 * ONE
    )
    usage = await limits.get_user_usage(str(uid))
    assert usage["search_limit"] == 8 and usage["plan_name"] == "Plus"

    await db.users.update_one(
        {"_id": uid}, {"$set": {"plan.until": NOW - timedelta(days=1)}}
    )
    q = await left(db, uid)
    assert q["daily_token_limit"] == settings.free_daily_token_limit
    assert (await limits.get_user_usage(str(uid)))["plan_name"] is None


@pytest.mark.anyio
async def test_a_plan_replaces_unlimited_access_and_private_limits(env):
    c, db, who, uid = env
    await db.users.update_one(
        {"_id": uid},
        {"$set": {"admin_overrides": {"full_access": True, "daily_token_limit": 0}}},
    )
    pid = (await new_plan(c)).json()["id"]
    await c.put(f"/adm/users/{uid}/plan", json={"plan_id": pid})
    q = await left(db, uid)
    assert q["unlimited"] is False and q["daily_token_limit"] == 500 * ONE
    await c.put(f"/adm/users/{uid}/plan", json={"plan_id": None})
    assert (await left(db, uid))["daily_token_limit"] == settings.free_daily_token_limit


@pytest.mark.anyio
@pytest.mark.parametrize(
    "bad",
    [{"daily_credits": 0}, {"monthly_credits": 10}, {"name": " "}, {"searches": 0}],
)
async def test_no_plan_can_be_unlimited_or_empty(env, bad):
    assert (await new_plan(env[0], **bad)).status_code == 422


@pytest.mark.anyio
async def test_a_plan_in_use_cannot_be_deleted_and_an_edit_reaches_its_users(env):
    c, db, who, uid = env
    pid = (await new_plan(c)).json()["id"]
    await c.put(f"/adm/users/{uid}/plan", json={"plan_id": pid})
    assert (await c.delete(f"/adm/plans/{pid}")).status_code == 409
    body = {
        "name": "Plus",
        "daily_credits": 700,
        "monthly_credits": 9000,
        "searches": 8,
    }
    assert (await c.put(f"/adm/plans/{pid}", json=body)).status_code == 200
    assert (await left(db, uid))["daily_token_limit"] == 700 * ONE
    assert (await c.get("/adm/plans")).json()["plans"][0]["users"] == 1
    await c.put(f"/adm/users/{uid}/plan", json={"plan_id": None})
    assert (await c.delete(f"/adm/plans/{pid}")).status_code == 200


@pytest.mark.anyio
async def test_a_private_limit_of_zero_is_refused(env):
    c, db, who, uid = env
    r = await c.patch(f"/adm/users/{uid}/access", json={"daily_token_limit": 0})
    assert r.status_code == 422


@pytest.mark.anyio
async def test_accounts_with_unlimited_ai_are_listed(env):
    c, db, who, uid = env
    assert (await c.get("/adm/plans")).json()["unlimited"] == []
    await c.patch(f"/adm/users/{uid}/access", json={"full_access_duration_hours": 12})
    rows = (await c.get("/adm/plans")).json()["unlimited"]
    assert [r["email"] for r in rows] == ["riley@example.com"]


# ── offers ───────────────────────────────────────────────────────────────────
@pytest.mark.anyio
async def test_offer_credits_are_spent_first_and_leave_the_allowance_alone(env):
    c, db, who, uid = env
    assert (await new_offer(c)).status_code == 200
    user = await db.users.find_one({"_id": uid})
    assert (await limits.check_ai_token_quota(user))[0]
    assert (await left(db, uid))["promo_tokens_remaining"] == 50 * ONE
    ledger = await spend(uid)
    used = ledger[0]["credits"]
    assert 0 < used <= 50
    q = await left(db, uid)
    assert q["promo_tokens_remaining"] == (50 - used) * ONE
    assert q["daily_tokens_used"] == 0 and q["monthly_tokens_used"] == 0
    await ai_usage.refund_ai_usage(str(uid), ledger)
    assert (await left(db, uid))["promo_tokens_remaining"] == 50 * ONE


@pytest.mark.anyio
async def test_offer_credits_help_a_user_who_has_none_left_and_end_on_time(env):
    c, db, who, uid = env
    await db.users.update_one(
        {"_id": uid},
        {"$set": {"usage.ai_daily.total_tokens": settings.free_daily_token_limit}},
    )
    user = await db.users.find_one({"_id": uid})
    assert not (await limits.check_ai_token_quota(user))[0]
    pid = (await new_offer(c)).json()["id"]
    assert (await limits.check_ai_token_quota(user))[0]
    ok, _, hold = await limits.reserve_credits(user, "chat")
    assert ok
    await limits.release_credits(str(uid), hold)
    await db.users.update_one(
        {"_id": uid},
        {"$set": {f"promo_credits.{pid}.expires_at": NOW - timedelta(hours=1)}},
    )
    await db.promos.update_one({}, {"$set": {"ends_at": NOW - timedelta(hours=1)}})
    assert not (await limits.check_ai_token_quota(user))[0]


@pytest.mark.anyio
async def test_nobody_gets_an_offer_twice_and_never_more_people_than_allowed(env):
    c, db, who, uid = env
    ids = [ObjectId() for _ in range(6)]
    await db.users.insert_many([{"_id": i, "email": f"{i}@x.com"} for i in ids])
    await new_offer(c, max_people=3)
    users = await db.users.find({"_id": {"$in": ids}}).to_list(10)
    await asyncio.gather(*[promos.claim_live(u) for u in users for _ in range(3)])
    got = await db.users.count_documents(
        {"promo_credits": {"$exists": True, "$ne": {}}}
    )
    assert got == 3
    assert (await db.promos.find_one({}))["claimed"] == 3
    assert [
        u
        async for u in db.users.find({"_id": {"$in": ids}})
        if promos.credits_left(u) > 50 * ONE
    ] == []


@pytest.mark.anyio
async def test_offers_not_started_stopped_or_for_another_plan_give_nothing(env):
    c, db, who, uid = env
    await new_offer(c, starts_at=iso(1))
    pid = (await new_offer(c)).json()["id"]
    assert (await c.post(f"/adm/promos/{pid}/stop")).status_code == 200
    plan = (await new_plan(c)).json()["id"]
    await new_offer(c, audience=plan)
    user = await db.users.find_one({"_id": uid})
    await promos.claim_live(user)
    assert (await left(db, uid))["promo_tokens_remaining"] == 0
    await c.put(f"/adm/users/{uid}/plan", json={"plan_id": plan})
    await promos.claim_live(await db.users.find_one({"_id": uid}))
    assert (await left(db, uid))["promo_tokens_remaining"] == 50 * ONE


@pytest.mark.anyio
async def test_a_stopped_offer_takes_back_what_was_not_used(env):
    c, db, who, uid = env
    pid = (await new_offer(c)).json()["id"]
    await promos.claim_live(await db.users.find_one({"_id": uid}))
    await c.post(f"/adm/promos/{pid}/stop")
    assert (await left(db, uid))["promo_tokens_remaining"] == 0


@pytest.mark.anyio
async def test_a_promo_code_works_once_and_says_why_when_it_does_not(env):
    c, db, who, uid = env
    await new_offer(c, code="friday50")
    assert (
        await new_offer(c, code="FRIDAY50")
    ).status_code == 422  # one code, one offer
    who["id"] = uid
    user = await db.users.find_one({"_id": uid})
    await promos.claim_live(user)
    assert (await left(db, uid))[
        "promo_tokens_remaining"
    ] == 0  # a code is never automatic
    r = await c.post("/users/promo-code", json={"code": " Friday50 "})
    assert r.status_code == 200 and "50" in r.json()["message"]
    assert (await left(db, uid))["promo_tokens_remaining"] == 50 * ONE
    again = await c.post("/users/promo-code", json={"code": "FRIDAY50"})
    assert again.status_code == 409 and "already" in again.json()["detail"]
    wrong = await c.post("/users/promo-code", json={"code": "NOPE"})
    assert wrong.status_code == 404


@pytest.mark.anyio
async def test_a_free_cv_is_used_once_costs_nothing_and_comes_back_on_failure(env):
    c, db, who, uid = env
    await db.users.update_one(
        {"_id": uid},
        {"$set": {"usage.ai_daily.total_tokens": settings.free_daily_token_limit}},
    )
    await new_offer(c, kind="pack", amount=1)
    user = await db.users.find_one({"_id": uid})
    await promos.claim_live(user)
    ok, _, hold = await limits.reserve_credits(user, "pack")
    assert ok and promos.is_free_pack(hold)
    promos.charge_nothing()
    ledger = await spend(uid)
    assert ledger[0]["credits"] == 0
    assert not (await limits.reserve_credits(user, "pack"))[0]
    await promos.return_pack(str(uid), hold)
    assert (await limits.reserve_credits(user, "pack"))[0]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "bad",
    [
        {"amount": 0},
        {"max_people": 0},
        {"ends_at": iso(-2)},
        {"name": ""},
        {"audience": "nope"},
        {"code": "a b"},
    ],
)
async def test_an_offer_needs_an_amount_an_end_and_a_limit(env, bad):
    assert (await new_offer(env[0], **bad)).status_code == 422


@pytest.mark.anyio
async def test_a_message_for_users_follows_the_offer(env):
    c, db, who, uid = env
    pid = (await new_offer(c, message="50 extra credits until tonight")).json()["id"]
    bar = await db.announcements.find_one({})
    assert bar["kind"] == "promo" and bar["active"] is True
    await c.post(f"/adm/promos/{pid}/stop")
    assert (await db.announcements.find_one({}))["active"] is False


@pytest.mark.anyio
async def test_only_the_admin_manages_plans_and_offers(env):
    c, db, who, uid = env
    who["id"] = uid
    assert (await new_plan(c)).status_code == 403
    assert (await new_offer(c)).status_code == 403
    assert (await c.get("/adm/plans")).status_code == 403
    assert (await c.get("/adm/promos")).status_code == 403
    r = await c.put(f"/adm/users/{uid}/plan", json={"plan_id": None})
    assert r.status_code == 403
