"""Scoring again must never delete or overwrite a good score when credits or quota run
out or the AI fails. Checked through the API the Applications board and job page use."""

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from config import settings
from core import rate_limit
from deps import get_current_user
from routes import jobs as jobs_routes
from services import rating
from services.rating import JobRating
from tests.conftest import FakeEmbeddings, FakeStructuredLLM

OLD = {
    "score": 8,
    "matched_strengths": ["Python APIs"],
    "gaps": ["[Preferred] Kubernetes"],
    "verdict": "Strong fit, apply.",
}
N = 5


def _new():
    return JobRating(
        score=7,
        matched_strengths=["Python"],
        gaps=[],
        verdict="Good fit.",
        auto_reject=False,
    )


@pytest.fixture
async def board(mongo_db, monkeypatch):
    """Five tracked jobs, all scored 8, and the app's own routes over them."""
    llm = FakeStructuredLLM([])

    async def none(*a, **k):
        return None

    monkeypatch.setattr(rating, "get_rating_llm", lambda **k: llm)
    monkeypatch.setattr(rating, "get_embeddings", lambda: FakeEmbeddings())
    monkeypatch.setattr(rating, "_get_cv_embedding", none)
    monkeypatch.setattr(rating, "_get_jd_embedding", none)
    monkeypatch.setattr(rating.asyncio, "sleep", none)
    monkeypatch.setattr(rating, "RATING_CONCURRENCY", 1)
    rate_limit._hits.clear()

    uid = ObjectId()
    await mongo_db.users.insert_one(
        {
            "_id": uid,
            "email": "u@example.com",
            "cv": {"structured": {"name": "Riley", "skills": [], "experience": []}},
        }
    )
    for n in range(N):
        await mongo_db.jobs.insert_one(
            {
                "crawled_by": str(uid),
                "title": f"Backend Engineer {n}",
                "company": "Acme",
                "full_text": "Required: Python, FastAPI, MongoDB. Own services. " * 20,
                "ratings": {str(uid): dict(OLD)},
                f"status_{uid}": "SAVED",
            }
        )

    async def current():
        return await mongo_db.users.find_one({"_id": uid})

    app = FastAPI()
    app.include_router(jobs_routes.router)
    app.dependency_overrides[get_current_user] = current
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://t",
    ) as c:

        async def seen():
            """(score, verdict) of every job, as the user's job page gets them."""
            out = []
            async for j in mongo_db.jobs.find({}, {"_id": 1}):
                body = (await c.get(f"/jobs/{j['_id']}")).json()
                out.append((body["score"], body["verdict"]))
            return out

        yield c, llm, seen, mongo_db, str(uid)
    rate_limit._hits.clear()


KEPT = (8, OLD["verdict"])


@pytest.mark.anyio
@pytest.mark.parametrize("short_of", ["rating quota", "credits"])
async def test_running_out_mid_batch_keeps_the_scores_not_redone(
    board, monkeypatch, short_of
):
    c, llm, seen, db, uid = board
    limits = {"rating_limit": 2}
    if short_of == "credits":
        monkeypatch.setattr(settings, "credits_only", True)
        # one credit: the first job is held, then the fake charge below uses it up
        limits = {
            "daily_token_limit": settings.credit_tokens,
            "monthly_token_limit": settings.credit_tokens,
        }
        from services.ai_usage import record_ai_usage

        real = llm.ainvoke

        async def charged(messages):
            await record_ai_usage(
                uid,
                operation="rating",
                provider="openai",
                model="x",
                prompt_tokens=settings.credit_tokens,
                completion_tokens=0,
            )
            return await real(messages)

        llm.ainvoke = charged
    await db.users.update_one(
        {"_id": ObjectId(uid)}, {"$set": {"admin_overrides": limits}}
    )
    llm.responses = [_new() for _ in range(N)]

    r = await c.post("/jobs/rate-all?scope=saved")
    assert r.status_code == 200, r.text

    scores = await seen()
    done = 2 if short_of == "rating quota" else 1
    want = [(7, "Good fit.")] * done + [KEPT] * (N - done)
    assert sorted(scores, key=str) == sorted(want, key=str)


@pytest.mark.anyio
@pytest.mark.parametrize("answer", [RuntimeError("provider down"), None])
async def test_bulk_rescore_with_a_failing_ai_keeps_every_score(board, answer):
    c, llm, seen, *_ = board
    llm.responses = [answer] * 30  # None: the model never returns a rating
    assert (await c.post("/jobs/rate-all?scope=saved")).status_code == 200
    assert await seen() == [KEPT] * N


@pytest.mark.anyio
async def test_single_rescore_with_a_failing_ai_keeps_the_score_and_says_so(board):
    c, llm, seen, db, _ = board
    llm.responses = [RuntimeError("provider down")] * 30
    job = await db.jobs.find_one({})
    r = await c.post(f"/jobs/{job['_id']}/rate")
    assert r.status_code == 502, r.text
    assert "old score is kept" in r.json()["detail"]
    assert await seen() == [KEPT] * N


@pytest.mark.anyio
async def test_a_first_score_that_fails_still_shows_the_failure(board):
    c, llm, _, db, uid = board
    await db.jobs.update_many({}, {"$unset": {f"ratings.{uid}": ""}})
    llm.responses = [RuntimeError("provider down")] * 30
    job = await db.jobs.find_one({})
    r = await c.post(f"/jobs/{job['_id']}/rate")
    assert r.status_code == 200 and r.json()["verdict"].startswith("Rating failed")


@pytest.mark.anyio
async def test_bulk_rescore_that_crashes_keeps_every_score(board, monkeypatch):
    c, _, seen, *_ = board

    async def crash(job, user):
        raise RuntimeError("scoring crashed")

    monkeypatch.setattr(rating, "rate_job_for_user", crash)
    assert (await c.post("/jobs/rate-all?scope=saved")).status_code == 200
    assert await seen() == [KEPT] * N


@pytest.mark.anyio
@pytest.mark.parametrize("path", ["one job", "bulk"])
async def test_an_answer_that_is_thrown_away_is_not_charged(board, monkeypatch, path):
    """The model did answer and was paid for, but the old score stays: give it back."""
    c, _, seen, db, uid = board
    from services.ai_usage import record_ai_usage

    async def not_enough(job, user):
        await record_ai_usage(
            uid,
            operation="rating",
            provider="openai",
            model="x",
            prompt_tokens=500,
            completion_tokens=0,
        )
        return {"score": 0, "insufficient_info": True, "verdict": "Not enough info."}

    monkeypatch.setattr(settings, "credits_only", False)
    monkeypatch.setattr(jobs_routes, "rate_job_for_user", not_enough)
    monkeypatch.setattr(rating, "rate_job_for_user", not_enough)
    if path == "one job":
        job = await db.jobs.find_one({})
        assert (await c.post(f"/jobs/{job['_id']}/rate")).status_code == 502
    else:
        assert (await c.post("/jobs/rate-all?scope=saved")).status_code == 200

    assert await seen() == [KEPT] * N
    usage = (await db.users.find_one({"_id": ObjectId(uid)}))["usage"]
    assert usage["ai_daily"]["total_tokens"] == 0
    # the jobs rated today still count from their old records, not from these attempts
    assert usage.get("ratings", 0) == 0
