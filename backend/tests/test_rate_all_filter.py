"""Rate-all must not send a finished 0/10 rating to the model again (it re-billed every poor match)."""

import pytest

from services.rating import RATING_IN_PROGRESS, unrated_jobs_filter

UID = "u1"


async def _job(db, title, rating=None, **extra):
    doc = {"title": title, "crawled_by": UID, **extra}
    if rating is not None:
        doc["ratings"] = {UID: rating}
    await db.jobs.insert_one(doc)


@pytest.mark.anyio
async def test_only_unrated_and_failed_jobs_are_queued(mongo_db):
    await _job(mongo_db, "never rated")
    await _job(
        mongo_db, "failed", {"score": 0, "verdict": "Rating failed. Try again later."}
    )
    await _job(
        mongo_db,
        "no cv",
        {"score": 0, "verdict": "No CV uploaded. Upload your CV first."},
    )
    await _job(
        mongo_db,
        "real zero",
        {"score": 0, "verdict": "Poor fit: senior role, 8 years asked."},
    )
    await _job(mongo_db, "real five", {"score": 5, "verdict": "Decent fit."})
    await _job(mongo_db, "claimed", {"score": 0, "verdict": RATING_IN_PROGRESS})
    got = {j["title"] async for j in mongo_db.jobs.find(unrated_jobs_filter(UID))}
    assert got == {"never rated", "failed", "no cv"}


@pytest.mark.anyio
async def test_a_thin_jd_rating_is_still_redone(mongo_db):
    await _job(
        mongo_db,
        "thin",
        {"score": 4, "verdict": "ok"},
        full_text="Job title: Dev. Short.",
    )
    got = {j["title"] async for j in mongo_db.jobs.find(unrated_jobs_filter(UID))}
    assert got == {"thin"}


# ── after a search only the top N are scored; the rest wait for the button ──
import math
from datetime import datetime, timezone

from bson import ObjectId

from config import settings
from services import rating as rating_mod


def _vec(angle):
    return [math.cos(angle), math.sin(angle)]


@pytest.mark.anyio
async def test_pick_top_by_similarity_keeps_the_closest_n(monkeypatch):
    cv = _vec(0.0)
    jobs = [{"_id": i, "emb": _vec(a)} for i, a in enumerate([1.2, 0.1, 0.8, 0.3, 1.5])]

    async def fake_jd(job, embeddings, user_id=None):
        return job["emb"]

    monkeypatch.setattr(rating_mod, "_get_jd_embedding", fake_jd)
    top = await rating_mod.pick_top_by_similarity(jobs, cv, object(), "u", 2)
    assert [j["_id"] for j in top] == [1, 3]  # angles 0.1 and 0.3 are nearest the CV


@pytest.mark.anyio
async def test_pick_top_without_embeddings_keeps_the_newest_n():
    jobs = [
        {"_id": i, "crawled_at": datetime(2026, 12, 1 + i, tzinfo=timezone.utc)}
        for i in range(5)
    ]
    top = await rating_mod.pick_top_by_similarity(jobs, None, None, "u", 2)
    assert [j["_id"] for j in top] == [4, 3]


@pytest.mark.anyio
async def test_pick_top_returns_everything_when_n_is_big_enough(monkeypatch):
    jobs = [{"_id": 1}, {"_id": 2}]
    assert await rating_mod.pick_top_by_similarity(jobs, None, None, "u", 6) == jobs


@pytest.mark.anyio
async def test_rate_all_with_top_n_scores_only_the_best_and_leaves_the_rest_unscored(
    mongo_db, monkeypatch
):
    uid = ObjectId()
    await mongo_db.users.insert_one(
        {"_id": uid, "email": "t@example.com", "cv": {"x": 1}}
    )
    angles = [1.4, 0.1, 1.0, 0.2, 0.6, 1.3, 0.3, 0.9]
    ids = []
    for i, a in enumerate(angles):
        res = await mongo_db.jobs.insert_one(
            {
                "title": f"job{i}",
                "crawled_by": str(uid),
                "emb": _vec(a),
                "crawled_at": datetime.now(timezone.utc),
                "full_text": "x" * 200,
            }
        )
        ids.append(res.inserted_id)

    async def cv_emb(user):
        return _vec(0.0)

    async def jd_emb(job, embeddings, user_id=None):
        return job["emb"]

    async def rate(job, user):
        return {"score": 6, "verdict": "fine", "matched_strengths": [], "gaps": []}

    async def ok_quota(user):
        return True, ""

    async def ok_inc(user, jobs_to_rate=1):
        return True, "", 1

    async def rem(user):
        return 99

    monkeypatch.setattr(rating_mod, "_get_cv_embedding", cv_emb)
    monkeypatch.setattr(rating_mod, "get_embeddings", lambda: object())
    monkeypatch.setattr(rating_mod, "_get_jd_embedding", jd_emb)
    monkeypatch.setattr(rating_mod, "rate_job_for_user", rate)
    monkeypatch.setattr(rating_mod, "check_ai_token_quota", ok_quota)
    monkeypatch.setattr(rating_mod, "check_and_increment_rating", ok_inc)
    monkeypatch.setattr(rating_mod, "get_remaining_ratings", rem)
    monkeypatch.setattr(rating_mod, "EMBEDDING_SIMILARITY_CUTOFF", -2.0)
    monkeypatch.setattr(rating_mod, "is_stale", lambda j: False)

    user = await mongo_db.users.find_one({"_id": uid})
    out = await rating_mod.rate_all_jobs_for_user(user, top_n=3)
    assert out["rated"] == 3

    rated = {
        j["title"]
        async for j in mongo_db.jobs.find({f"ratings.{uid}": {"$exists": True}})
    }
    assert rated == {"job1", "job3", "job6"}  # angles 0.1, 0.2, 0.3: closest to the CV
    waiting = await mongo_db.jobs.count_documents(
        {f"ratings.{uid}": {"$exists": False}}
    )
    assert waiting == 5

    # "Score the rest": no top_n, the 5 left are all scored
    out = await rating_mod.rate_all_jobs_for_user(
        await mongo_db.users.find_one({"_id": uid})
    )
    assert out["rated"] == 5


def test_auto_score_default_is_six():
    assert settings.auto_score_top_n == 6


@pytest.mark.anyio
@pytest.mark.parametrize("auto,expect", [(True, 6), (False, None)])
async def test_route_auto_flag_decides_top_n(mongo_db, monkeypatch, auto, expect):
    import httpx
    from fastapi import FastAPI

    from deps import get_current_user
    from routes import jobs as jobs_routes

    me = {"_id": ObjectId(), "email": "r@example.com"}
    for i in range(10):
        await mongo_db.jobs.insert_one({"title": f"j{i}", "crawled_by": str(me["_id"])})
    seen = {}

    async def spy(user, queue_filter=None, top_n=None):
        seen["top_n"] = top_n

    async def ok(user):
        return True, ""

    async def rem(user):
        return 50

    monkeypatch.setattr(jobs_routes, "rate_all_jobs_for_user", spy)
    monkeypatch.setattr(jobs_routes, "check_ai_token_quota", ok)
    monkeypatch.setattr(jobs_routes, "get_remaining_ratings", rem)
    app = FastAPI()
    app.include_router(jobs_routes.router)
    app.dependency_overrides[get_current_user] = lambda: me
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        r = await c.post("/jobs/rate-all", params={"auto": "true"} if auto else {})
    body = r.json()
    assert seen["top_n"] == expect
    assert body["queued"] == 10
    assert body["left_for_later"] == (4 if auto else 0)
    assert body["will_rate_up_to"] == (6 if auto else 10)
