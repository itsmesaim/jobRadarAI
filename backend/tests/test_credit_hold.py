"""Credits are held before a model call: released after it, refunded on failure, and never
locked by a request that died. When credits cover one call, only one parallel request may
start a model call."""

import asyncio
import re
import time

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from config import settings
from core import rate_limit
from deps import get_current_user
from routes import jobs as jobs_routes
from services import limits
from services.ai_usage import record_ai_usage
from tests import redteam_fake as rt

ONE = settings.credit_tokens
N = 5


@pytest.fixture
async def user(mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "credits_only", True)
    uid = ObjectId()
    await mongo_db.users.insert_one(
        {
            "_id": uid,
            "email": "u@example.com",
            "admin_overrides": {"daily_token_limit": ONE, "monthly_token_limit": ONE},
        }
    )

    async def fresh():
        return await mongo_db.users.find_one({"_id": uid})

    return fresh


async def charge(u):
    await record_ai_usage(
        str(u["_id"]),
        operation="rating",
        provider="openai",
        model="x",
        prompt_tokens=100,
        completion_tokens=10,
    )


@pytest.mark.anyio
async def test_a_hold_blocks_the_next_one_until_released(user):
    async with limits.credit_hold(await user(), "rating") as first:
        assert first.ok
        async with limits.credit_hold(await user(), "rating") as second:
            assert not second.ok and "another request" in second.message
    async with limits.credit_hold(await user(), "rating") as third:
        assert third.ok
    assert (await user())["credit_holds"] == []


@pytest.mark.anyio
async def test_success_keeps_the_real_charge(user):
    async with limits.credit_hold(await user(), "rating"):
        await charge(await user())
    assert (await user())["usage"]["ai_daily"]["total_tokens"] > 0


@pytest.mark.anyio
@pytest.mark.parametrize("how", ["raise", "failed"])
async def test_failure_refunds_and_releases(user, how):
    try:
        async with limits.credit_hold(await user(), "rating") as hold:
            await charge(await user())
            if how == "raise":
                raise RuntimeError("boom")
            hold.failed = True
    except RuntimeError:
        pass
    u = await user()
    assert u["usage"]["ai_daily"]["total_tokens"] == 0 and u["credit_holds"] == []


@pytest.mark.anyio
async def test_a_crashed_request_does_not_lock_credits(user, monkeypatch):
    ok, _, hold = await limits.reserve_credits(await user(), "rating")
    assert ok and hold  # the process dies here: nothing releases it
    assert not (await limits.reserve_credits(await user(), "rating"))[0]
    later = time.time() + limits.HOLD_SECONDS + 1
    monkeypatch.setattr(limits.time, "time", lambda: later)
    assert (await limits.reserve_credits(await user(), "rating"))[0]
    assert len((await user())["credit_holds"]) == 1  # the dead one is gone


@pytest.fixture
async def api(mongo_db, monkeypatch):
    rt.install(monkeypatch)
    rate_limit._hits.clear()
    monkeypatch.setattr(settings, "credits_only", True)

    async def one_credit(
        user,
    ):  # "enough for one": a pack is estimated at the one credit left
        return 1

    monkeypatch.setattr(limits, "_pack_estimate_credits", one_credit)
    uid = ObjectId()
    await mongo_db.users.insert_one(
        {
            "_id": uid,
            "email": "u@example.com",
            "name": "U",
            "cv": {
                "structured": {
                    "name": "Riley",
                    "summary": "Python developer",
                    "skills": [],
                    "experience": [],
                },
                "raw_text": "Riley Python",
            },
            # exactly one credit left
            "admin_overrides": {
                "daily_token_limit": settings.credit_tokens,
                "monthly_token_limit": settings.credit_tokens,
            },
        }
    )
    jobs = []
    for n in range(N):
        mark = f"JOBMARK{n}"
        r = await mongo_db.jobs.insert_one(
            {
                "crawled_by": str(uid),
                "title": mark,
                "company": "Acme",
                "full_text": f"{mark} Python FastAPI developer with MongoDB and Docker. "
                * 20,
                "ratings": {str(uid): {"score": 8, "gaps": []}},
                f"status_{uid}": "SAVED",
            }
        )
        jobs.append(str(r.inserted_id))

    async def current():
        return await mongo_db.users.find_one({"_id": uid})

    app = FastAPI()
    app.include_router(jobs_routes.router)
    app.dependency_overrides[get_current_user] = current
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://t",
    ) as c:
        yield c, jobs
    rate_limit._hits.clear()


def started() -> set[str]:
    """Which requests reached the model, told apart by the marker each one carries."""
    return {m for s, h in rt.PROMPTS for m in re.findall(r"(?:JOB|REQ)MARK\d", h)}


ACTIONS = {
    "chat": lambda c, j, n: c.post(
        f"/jobs/{j}/chat", json={"message": "why is my score 8?"}
    ),
    "rate": lambda c, j, n: c.post(f"/jobs/{j}/rate"),
    "apply_pack": lambda c, j, n: c.get(f"/jobs/{j}/apply-pack"),
    "rating_feedback": lambda c, j, n: c.post(
        f"/jobs/{j}/rating-feedback", json={"comment": f"REQMARK{n} too senior"}
    ),
    "parse_text": lambda c, j, n: c.post(
        "/jobs/parse-text", json={"text": f"REQMARK{n} " + "some words here " * 30}
    ),
    "manual_add": lambda c, j, n: c.post(
        "/jobs/manual",
        json={
            "title": f"REQMARK{n}",
            "company": "Acme",
            "jd_text": f"REQMARK{n} Python FastAPI developer. " * 20,
        },
    ),
}


@pytest.mark.anyio
@pytest.mark.parametrize("action", ACTIONS)
async def test_one_call_of_credit_lets_one_parallel_request_through(api, action):
    c, jobs = api
    rt.Fake.delay = 0.3  # calls overlap, as with a real provider
    out = await asyncio.gather(*(ACTIONS[action](c, j, n) for n, j in enumerate(jobs)))
    await asyncio.sleep(1)
    assert (
        len(started()) == 1
    ), f"{len(started())} requests reached the model; statuses {[r.status_code for r in out]}"


@pytest.mark.anyio
async def test_after_the_credit_is_spent_the_next_request_is_refused(api):
    c, jobs = api
    # a rating that succeeds: a failed one is refunded, so it would not spend the credit
    rt.Fake.reply = staticmethod(
        lambda schema, system, human: schema(
            score=7, matched_strengths=[], gaps=[], verdict="ok", auto_reject=False
        )
    )
    assert (await c.post(f"/jobs/{jobs[0]}/rate")).status_code == 200
    assert (await c.post(f"/jobs/{jobs[1]}/rate")).status_code == 429


async def _run_batch(mongo_db, action):
    from routes import cv as cv_routes

    app = FastAPI()
    app.include_router(jobs_routes.router)
    app.include_router(cv_routes.router)

    async def current():
        return await mongo_db.users.find_one({})

    app.dependency_overrides[get_current_user] = current
    rt.Fake.delay = 0.3
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://t",
    ) as c:
        out = await asyncio.gather(*(action(c, n) for n in range(N)))
    await asyncio.sleep(1)
    return out


@pytest.mark.anyio
async def test_parallel_rate_all_starts_one_model_call(api, mongo_db):
    # a rating that succeeds: a failed one is refunded, so it would not spend the credit
    rt.Fake.reply = staticmethod(
        lambda schema, system, human: schema(
            score=7, matched_strengths=[], gaps=[], verdict="ok", auto_reject=False
        )
    )
    await mongo_db.jobs.update_many({}, {"$set": {"ratings": {}}})
    out = await _run_batch(mongo_db, lambda c, n: c.post("/jobs/rate-all"))
    assert len(started()) == 1, f"{len(started())}; {[r.status_code for r in out]}"


@pytest.mark.anyio
async def test_parallel_cv_uploads_start_one_model_call(api, mongo_db):
    out = await _run_batch(
        mongo_db,
        lambda c, n: c.post(
            "/cv/upload",
            files={
                "file": (
                    "cv.txt",
                    f"REQMARK{n} Riley Python developer. ".encode() * 20,
                    "text/plain",
                )
            },
        ),
    )
    assert len(started()) == 1, f"{len(started())}; {[r.status_code for r in out]}"
