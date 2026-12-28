"""Jooble switched off with one setting: no calls, no auto-scoring, no digests."""

from datetime import datetime, timezone

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from config import Settings, settings
from deps import get_current_user
from routes import crawler as crawler_routes
from routes import jobs as jobs_routes
from services import job_reminders, rating, subscriptions
from services.jooble_crawler import crawl_jobs_for_user_jooble

FULL = "We need a Python developer to build and run our APIs. " * 10


@pytest.fixture(autouse=True)
def _jooble_off(monkeypatch):
    monkeypatch.setattr(settings, "jooble_enabled", False, raising=False)
    monkeypatch.setattr(settings, "jooble_api_key", "k")


@pytest.fixture(autouse=True)
def calls(monkeypatch):
    """No test here reaches the network; every host asked for is written down."""
    hosts: list[str] = []

    async def no_network(self, request):
        hosts.append(request.url.host)
        raise httpx.ConnectError("down", request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", no_network)
    return hosts


@pytest.fixture
async def env(mongo_db):
    user = {
        "_id": ObjectId(),
        "email": "u@example.com",
        "primary_role": "Developer",
        "markets": [{"country": "Ireland", "cities": ["Dublin"]}],
    }
    await mongo_db.users.insert_one(user)

    async def current():
        return await mongo_db.users.find_one({"_id": user["_id"]})

    app = FastAPI()
    app.include_router(crawler_routes.router)
    app.include_router(jobs_routes.router)
    app.dependency_overrides[get_current_user] = current
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as c:
        yield c, mongo_db, user


async def _job(db, user, source="jooble", **over):
    doc = {
        "title": f"Dev {ObjectId()}",
        "company": "Acme",
        "url": "https://example.com/job",
        "full_text": FULL,
        "source": source,
        "crawled_by": str(user["_id"]),
        "crawled_at": datetime.now(timezone.utc),
        "ratings": {},
        **over,
    }
    return (await db.jobs.insert_one(doc)).inserted_id


def test_jooble_is_off_unless_switched_on():
    assert Settings.model_fields["jooble_enabled"].default is False


@pytest.mark.anyio
async def test_the_crawler_makes_no_call(env, calls):
    _, _, user = env
    res = await crawl_jobs_for_user_jooble(user)
    assert res == {"found": 0, "stored": 0, "skipped": 0, "errors": []}
    assert calls == []


def _ats(monkeypatch, boards):
    async def crawl(user, **kw):
        return {"found": boards, "stored": 0, "skipped": 0, "boards": boards}

    monkeypatch.setattr(crawler_routes, "crawl_jobs_for_user_ats_boards", crawl)


@pytest.mark.anyio
async def test_search_works_when_jsearch_is_not_configured(env, monkeypatch):
    c, _, _ = env
    _ats(monkeypatch, 1)
    r = await c.post("/crawler/search")
    assert r.status_code == 200
    assert r.json()["source_errors"] == [] and r.json()["warning"] is None


@pytest.mark.anyio
async def test_search_works_when_jsearch_is_down(env, monkeypatch):
    c, _, _ = env
    monkeypatch.setattr(settings, "openwebninja_api_key", "k")
    _ats(monkeypatch, 1)
    r = await c.post("/crawler/search")
    assert r.status_code == 200
    assert r.json()["warning"] == "Searched career boards. JSearch did not respond."


@pytest.mark.anyio
async def test_search_with_no_source_at_all_is_refunded(env, monkeypatch):
    c, db, _ = env
    _ats(monkeypatch, 0)
    r = await c.post("/crawler/search")
    assert r.status_code == 503
    assert (await db.users.find_one())["usage"]["searches"] == 0


@pytest.mark.anyio
async def test_old_jooble_jobs_are_not_auto_scored(env):
    _, db, user = env
    await _job(db, user)
    other = await _job(db, user, "jsearch")
    pasted = await _job(db, user, jd_pasted=True)
    saved = await _job(db, user, **{f"status_{user['_id']}": "SAVED"})
    for include_old in (False, True):
        ids = {
            j["_id"]
            for j in await rating.rateable_jobs(db, user, include_old=include_old)
        }
        assert ids == {other, pasted}
    assert await db.jobs.find_one({"_id": saved})


@pytest.mark.anyio
async def test_old_jooble_jobs_are_not_in_digests(env):
    _, db, user = env
    uid = str(user["_id"])
    score = {"ratings": {uid: {"score": 9, "verdict": "good"}}}
    await _job(db, user, **score)
    other = await _job(db, user, "jsearch", **score)
    got = await job_reminders.get_high_score_unapplied_jobs(uid, min_score=8)
    assert [j["id"] for j in got] == [str(other)]
    assert await job_reminders.count_high_score_unapplied_jobs(uid, min_score=8) == 1


@pytest.mark.anyio
async def test_pasting_the_full_description_clears_short_preview(env):
    c, db, user = env
    uid = str(user["_id"])
    jid = await _job(
        db,
        user,
        full_text="teaser",
        ratings={uid: {"score": 3}},
        **{f"status_{uid}": "APPLIED"},
    )
    assert (await c.get(f"/jobs/{jid}")).json()["short_preview"] is True
    r = await c.post(f"/jobs/{jid}/description", json={"jd_text": "too short"})
    assert r.status_code == 422
    r = await c.post(f"/jobs/{jid}/description", json={"jd_text": FULL})
    assert r.status_code == 200
    job = (await c.get(f"/jobs/{jid}")).json()
    assert job["short_preview"] is False and job["full_text"] == FULL.strip()
    doc = await db.jobs.find_one({"_id": jid})
    assert doc["ratings"] == {} and doc[f"status_{uid}"] == "APPLIED"


@pytest.mark.anyio
async def test_nobody_else_can_paste_into_a_job(env):
    c, db, _ = env
    jid = await _job(db, {"_id": ObjectId()})
    r = await c.post(f"/jobs/{jid}/description", json={"jd_text": FULL})
    assert r.status_code == 404
    assert (await db.jobs.find_one({"_id": jid}))["full_text"] == FULL


@pytest.mark.anyio
async def test_the_ui_is_told_and_admin_sees_no_jooble(env):
    c, _, _ = env
    assert (await c.get("/crawler/status")).json()["jooble_enabled"] is False
    assert [r["source"] for r in await subscriptions.overview()] == ["jsearch"]
