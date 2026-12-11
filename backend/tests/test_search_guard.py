"""Refresh + search again must not run two crawls or charge two searches."""

import asyncio
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from config import settings
from deps import get_current_user
from routes import crawler as crawler_routes
from services import limits


@pytest.fixture
async def client(mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "admin_email", "admin@example.com")
    monkeypatch.setattr(settings, "free_search_limit", 3)
    monkeypatch.setattr(settings, "free_daily_token_limit", 0)
    monkeypatch.setattr(settings, "free_monthly_token_limit", 0)
    user = {"_id": ObjectId(), "email": "s@example.com", "name": "S"}
    await mongo_db.users.insert_one(user)

    async def current_user():
        return await mongo_db.users.find_one({"_id": user["_id"]})

    app = FastAPI()
    app.include_router(crawler_routes.router)
    app.dependency_overrides[get_current_user] = current_user
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        yield c, mongo_db, user


def _fake_crawl(monkeypatch, gate=None, boom=False):
    async def crawl(user, **kw):
        if gate is not None:
            await gate.wait()
        if boom:
            raise RuntimeError("job board down")
        return {"found": 2, "stored": 1, "skipped": 1}

    for name in (
        "crawl_jobs_for_user_jooble",
        "crawl_jobs_for_user_jobsapi",
        "crawl_jobs_for_user_ats_boards",
    ):
        monkeypatch.setattr(crawler_routes, name, crawl)


async def _searches(db, user):
    doc = await db.users.find_one({"_id": user["_id"]})
    return int((doc.get("usage") or {}).get("searches", 0) or 0)


@pytest.mark.anyio
async def test_second_search_while_running_is_refused_and_free(client, monkeypatch):
    c, db, user = client
    gate = asyncio.Event()
    _fake_crawl(monkeypatch, gate=gate)
    first = asyncio.create_task(c.post("/crawler/search"))
    await asyncio.sleep(0.3)  # first crawl is now parked inside the fake crawler

    second = await c.post("/crawler/search")
    assert second.status_code == 409 and "already running" in second.json()["detail"]

    status = (await c.get("/crawler/status")).json()
    assert status["crawl_in_progress"] is True

    gate.set()
    assert (await first).status_code == 200
    assert await _searches(db, user) == 1  # only the first one was charged
    assert (await c.get("/crawler/status")).json()["crawl_in_progress"] is False
    assert (await c.post("/crawler/search")).status_code == 200  # lock was released


@pytest.mark.anyio
async def test_crashed_search_is_refunded_and_unlocks(client, monkeypatch):
    c, db, user = client
    _fake_crawl(monkeypatch, boom=True)
    with pytest.raises(RuntimeError):
        await c.post("/crawler/search")
    assert await _searches(db, user) == 0
    _fake_crawl(monkeypatch)
    assert (await c.post("/crawler/search")).status_code == 200


@pytest.mark.anyio
async def test_refused_by_limit_keeps_lock_free(client, monkeypatch):
    c, db, user = client
    _fake_crawl(monkeypatch)
    await db.users.update_one(
        {"_id": user["_id"]},
        {
            "$set": {
                "usage.last_reset": datetime.now(timezone.utc) + timedelta(hours=12),
                "usage.searches": 3,
            }
        },
    )
    assert (await c.post("/crawler/search")).status_code == 429
    assert (
        await c.post("/crawler/search")
    ).status_code == 429  # not a 409: lock was released


@pytest.mark.anyio
async def test_stale_lock_is_reclaimed(mongo_db):
    uid = str(ObjectId())
    await mongo_db.users.insert_one({"_id": ObjectId(uid), "email": "x@example.com"})
    assert await limits.claim_task(uid, "crawl", 600)
    assert not await limits.claim_task(uid, "crawl", 600)
    await mongo_db.users.update_one(
        {"_id": ObjectId(uid)},
        {"$set": {"tasks.crawl": datetime.now(timezone.utc) - timedelta(minutes=11)}},
    )
    assert await limits.claim_task(uid, "crawl", 600)


@pytest.mark.anyio
async def test_double_click_score_again_runs_once(mongo_db, monkeypatch):
    from routes import jobs as jobs_routes

    monkeypatch.setattr(settings, "admin_email", "admin@example.com")
    monkeypatch.setattr(settings, "free_daily_token_limit", 0)
    monkeypatch.setattr(settings, "free_monthly_token_limit", 0)
    uid = ObjectId()
    user = {"_id": uid, "email": "d@example.com", "name": "D"}
    await mongo_db.users.insert_one(user)
    job = {"_id": ObjectId(), "crawled_by": str(uid), "title": "T", "url": "u"}
    await mongo_db.jobs.insert_one(job)
    calls, gate = [], asyncio.Event()

    async def slow_rate(job_doc, u):
        calls.append(1)
        await gate.wait()
        return {"score": 5, "verdict": "ok", "matched_strengths": [], "gaps": []}

    monkeypatch.setattr(jobs_routes, "rate_job_for_user", slow_rate)

    async def current_user():
        return await mongo_db.users.find_one({"_id": uid})

    app = FastAPI()
    app.include_router(jobs_routes.router)
    app.dependency_overrides[get_current_user] = current_user
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        first = asyncio.create_task(c.post(f"/jobs/{job['_id']}/rate"))
        await asyncio.sleep(0.3)
        second = await c.post(f"/jobs/{job['_id']}/rate")
        assert second.status_code == 409
        gate.set()
        assert (await first).status_code == 200
    assert len(calls) == 1


@pytest.mark.anyio
async def test_a_failed_crawl_never_closes_expires_hides_or_deletes_any_job(
    client, monkeypatch
):
    c, db, user = client
    uid = str(user["_id"])
    old = datetime.now(timezone.utc) - timedelta(days=40)
    ids = []
    for i in range(3):
        r = await db.jobs.insert_one(
            {
                "crawled_by": uid,
                "title": f"Saved {i}",
                "url": f"https://x.test/{i}",
                "crawled_at": old,
                "closes_at": None,
                f"status_{uid}": "SAVED",
            }
        )
        ids.append(r.inserted_id)
    before = [await db.jobs.find_one({"_id": i}) for i in ids]
    _fake_crawl(monkeypatch, boom=True)
    with pytest.raises(RuntimeError):
        await c.post("/crawler/search")
    after = [await db.jobs.find_one({"_id": i}) for i in ids]
    assert after == before  # nothing changed
    assert not any(k.startswith(("closed_", "hidden_")) for d in after for k in d)
    assert await db.jobs.count_documents({"crawled_by": uid}) == 3


@pytest.mark.anyio
async def test_status_reports_the_topup_so_the_page_does_not_say_credits_used_up(
    client, monkeypatch
):
    """E2E bug: status had no top-up fields, so the page treated a topped-up user as out of credits."""
    c, db, user = client
    before = (await c.get("/crawler/status")).json()
    assert before["topup_credits_remaining"] == 0

    await limits.add_topup(str(user["_id"]), 50_000, months=None)
    after = (await c.get("/crawler/status")).json()
    assert after["topup_credits_remaining"] > 0
    assert "topup_expires_at" in after


@pytest.mark.anyio
async def test_status_tells_the_cost_of_scoring_the_rest(client):
    c, db, user = client
    for i in range(4):
        await db.jobs.insert_one({"title": f"j{i}", "crawled_by": str(user["_id"])})
    await db.rating_models.insert_one(
        {
            "provider": "openai",
            "model": "m-r",
            "purpose": "rating",
            "is_default": True,
            "active": True,
        }
    )
    from services import ai_credits

    await ai_credits.set_model_price(
        "openai", "m-r", input_per_m=0.2, output_per_m=1.25
    )
    s = (await c.get("/crawler/status")).json()
    assert s["unrated_count"] == 4 and s["auto_score_top_n"] == 6
    one = s["score_rest_credits"] // 4
    assert one >= 1 and s["score_rest_credits"] == one * 4
