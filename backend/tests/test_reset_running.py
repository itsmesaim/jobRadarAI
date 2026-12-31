"""Reset and AI work must never overlap: a long bulk run keeps its mark fresh (R17), and
nothing starts while a reset is running (R18)."""

from datetime import datetime, timedelta, timezone

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from config import settings
from core.security import hash_password
from deps import get_current_user
from routes import jobs as jobs_routes
from routes import users as users_routes
from services import limits, rating

pytestmark = pytest.mark.anyio

NOW = datetime.now(timezone.utc)
PASSWORD = "correct-horse-1"


async def _account(db, **extra) -> dict:
    user = {
        "_id": ObjectId(),
        "email": "u@example.com",
        "password_hash": hash_password(PASSWORD),
        "cv": {"structured": {"name": "Riley", "skills": [], "experience": []}},
        **extra,
    }
    await db.users.insert_one(user)
    return user


async def _jobs(db, uid: str, n: int) -> None:
    for i in range(n):
        await db.jobs.insert_one(
            {
                "crawled_by": uid,
                "url_hash": str(ObjectId()),
                "title": f"Backend Engineer {i}",
                "full_text": "Required: Python, FastAPI, MongoDB. Own services. " * 20,
                "ratings": {},
            }
        )


@pytest.fixture
def no_model(monkeypatch):
    """Bulk rating with no embeddings; returns the list of jobs sent to the model."""
    calls = []

    async def none(*a, **k):
        return None

    async def rate(job, user):
        calls.append(job["_id"])
        return {"score": 7, "verdict": "Good fit."}

    monkeypatch.setattr(rating, "_get_cv_embedding", none)
    monkeypatch.setattr(rating, "rate_job_for_user", rate)
    monkeypatch.setattr(rating, "RATING_CONCURRENCY", 1)
    return calls


async def test_each_job_of_a_long_bulk_run_marks_it_again(
    mongo_db, no_model, monkeypatch
):
    user = await _account(mongo_db)
    await _jobs(mongo_db, str(user["_id"]), 3)
    running = []

    async def slow(job, _):
        fresh = await mongo_db.users.find_one({"_id": user["_id"]})
        running.append(limits.task_running(fresh, "rate_all", 600))
        # as if this job had taken an hour: the next one must set the mark again
        await mongo_db.users.update_one(
            {"_id": user["_id"]},
            {"$set": {"tasks.rate_all": NOW - timedelta(hours=1)}},
        )
        return {"score": 7, "verdict": "Good fit."}

    monkeypatch.setattr(rating, "rate_job_for_user", slow)
    await rating.rate_all_jobs_for_user(user)
    assert running == [True, True, True]


@pytest.mark.parametrize("name", ["crawl", "rate_abc", "cv_upload"])
async def test_no_task_starts_during_a_reset(mongo_db, name):
    user = await _account(mongo_db, tasks={"reset": NOW})
    assert not await limits.claim_task(str(user["_id"]), name, 600)


async def test_a_reset_that_died_long_ago_blocks_nothing(mongo_db):
    user = await _account(mongo_db, tasks={"reset": NOW - timedelta(hours=1)})
    assert await limits.claim_task(str(user["_id"]), "crawl", 600)
    async with limits.credit_hold(user, "rating") as hold:
        assert hold.ok


@pytest.mark.parametrize("unlimited", [False, True])
async def test_no_model_call_starts_during_a_reset(mongo_db, unlimited):
    extra = {"admin_overrides": {"full_access": True}} if unlimited else {}
    user = await _account(mongo_db, tasks={"reset": NOW}, **extra)
    assert limits._has_unlimited_access(user) is unlimited
    for operation in ("rating", "chat", "embedding", "pack"):
        async with limits.credit_hold(user, operation) as hold:
            assert not hold.ok and "reset" in hold.message


async def test_a_bulk_run_does_not_start_during_a_reset(mongo_db, no_model):
    user = await _account(mongo_db, tasks={"reset": NOW})
    await _jobs(mongo_db, str(user["_id"]), 2)
    result = await rating.rate_all_jobs_for_user(user, top_n=6)
    assert result["rated"] == 0 and no_model == []
    fresh = await mongo_db.users.find_one({"_id": user["_id"]})
    assert "rate_all" not in fresh["tasks"] and "last_auto_score" not in fresh


def _client(mongo_db, user, router):
    app = FastAPI()
    app.include_router(router)

    async def current():
        return await mongo_db.users.find_one({"_id": user["_id"]})

    app.dependency_overrides[get_current_user] = current
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    )


async def test_a_job_is_not_added_during_a_reset(mongo_db):
    user = await _account(mongo_db, tasks={"reset": NOW})
    async with _client(mongo_db, user, jobs_routes.router) as c:
        r = await c.post(
            "/jobs/manual",
            json={"title": "Dev", "company": "Acme", "jd_text": "Python. " * 50},
        )
    assert r.status_code == 409, r.text
    assert await mongo_db.jobs.count_documents({}) == 0


async def test_the_reset_is_marked_before_it_looks_for_running_work(
    mongo_db, monkeypatch
):
    """Otherwise a search can start between the look and the mark."""
    monkeypatch.setattr(settings, "credits_only", False)
    user = await _account(mongo_db)
    real, started = users_routes.something_running, []

    async def a_search_tries_now(db, u):
        found = await real(db, u)
        started.append(await limits.claim_task(str(user["_id"]), "crawl", 600))
        return found

    monkeypatch.setattr(users_routes, "something_running", a_search_tries_now)
    async with _client(mongo_db, user, users_routes.router) as c:
        r = await c.post(
            "/users/data-reset", json={"password": PASSWORD, "confirm": "RESET"}
        )
    assert r.status_code == 200, r.text
    assert started == [False]


async def test_a_refused_reset_leaves_no_mark(mongo_db):
    user = await _account(mongo_db, tasks={"crawl": NOW})
    async with _client(mongo_db, user, users_routes.router) as c:
        r = await c.post(
            "/users/data-reset", json={"password": PASSWORD, "confirm": "RESET"}
        )
    assert r.status_code == 409, r.text
    fresh = await mongo_db.users.find_one({"_id": user["_id"]})
    assert "reset" not in fresh["tasks"]
