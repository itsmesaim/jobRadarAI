"""Cross-user access: user A must never read or change user B's jobs, chat,
CV or skill overrides. Every LLM/embedding getter is replaced with one that
raises, so a missing ownership check can never turn into a paid API call."""

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from core import rate_limit
from deps import get_current_user
from routes import cv as cv_routes
from routes import jobs as jobs_routes
from routes import users as users_routes


def _no_llm(*a, **k):
    raise RuntimeError("real LLM/embedding call attempted in a test")


@pytest.fixture
async def two_users(mongo_db, monkeypatch):
    import services.llm as llm_mod

    for name in ("get_llm", "get_rating_llm", "get_embeddings", "_make_llm"):
        monkeypatch.setattr(llm_mod, name, _no_llm)
    for mod in ("services.rating", "services.job_chat", "services.cv_parser"):
        for name in ("get_llm", "get_rating_llm", "get_embeddings"):
            monkeypatch.setattr(f"{mod}.{name}", _no_llm, raising=False)
    rate_limit._hits.clear()

    a = {"_id": ObjectId(), "email": "a@example.com", "name": "A", "password_hash": "x"}
    b = {
        "_id": ObjectId(),
        "email": "b@example.com",
        "name": "B",
        "password_hash": "x",
        "cv": {"raw_text": "B private CV", "structured": {"name": "B"}},
        "skill_overrides": {"rust": "B uses Rust daily"},
    }
    await mongo_db.users.insert_many([a, b])
    bid = str(b["_id"])
    res = await mongo_db.jobs.insert_one(
        {
            "crawled_by": bid,
            "title": "B's job",
            "full_text": "x" * 300,
            "ratings": {bid: {"score": 9, "verdict": "great"}},
            "job_threads": {bid: [{"role": "user", "content": "B secret question"}]},
            f"status_{bid}": "SAVED",
        }
    )

    current = {"user": a}

    async def current_user():
        return await mongo_db.users.find_one({"_id": current["user"]["_id"]})

    app = FastAPI()
    for r in (jobs_routes.router, users_routes.router, cv_routes.router):
        app.include_router(r)
    app.dependency_overrides[get_current_user] = current_user
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        yield c, mongo_db, a, b, str(res.inserted_id), current


# ── jobs: every per-job route answers 404 for someone else's job ────────────

JOB_ROUTES = [
    ("GET", "/jobs/{id}", None),
    ("DELETE", "/jobs/{id}", None),
    ("PATCH", "/jobs/{id}/status", {"status": "REJECTED"}),
    ("POST", "/jobs/{id}/rate", None),
    ("POST", "/jobs/{id}/rating-feedback", {"comment": "spam", "stars": 1}),
    ("GET", "/jobs/{id}/brief", None),
    ("GET", "/jobs/{id}/apply-pack", None),
    ("GET", "/jobs/{id}/apply-pack/cv.pdf", None),
    ("GET", "/jobs/{id}/apply-pack/cover-letter.pdf", None),
    ("GET", "/jobs/{id}/chat", None),
    ("POST", "/jobs/{id}/chat", {"message": "why is my score 9?"}),
]


@pytest.mark.anyio
@pytest.mark.parametrize("method,path,body", JOB_ROUTES)
async def test_other_users_job_is_404(two_users, method, path, body):
    c, db, a, b, job_id, _ = two_users
    before = await db.jobs.find_one({"_id": ObjectId(job_id)})
    r = await c.request(method, path.format(id=job_id), json=body)
    assert r.status_code == 404, r.text
    assert "B secret" not in r.text and "great" not in r.text
    after = await db.jobs.find_one({"_id": ObjectId(job_id)})
    assert after == before  # nothing written to B's job


MALFORMED_ROUTES = JOB_ROUTES


@pytest.mark.anyio
@pytest.mark.parametrize("method,path,body", MALFORMED_ROUTES)
async def test_malformed_job_id_is_not_500(two_users, method, path, body):
    c, *_ = two_users
    r = await c.request(method, path.format(id="not-an-objectid"), json=body)
    assert r.status_code in (400, 404, 422), r.text


@pytest.mark.anyio
async def test_job_list_only_shows_own_jobs(two_users):
    c, db, a, b, _, _ = two_users
    await db.jobs.insert_one({"crawled_by": str(a["_id"]), "title": "A's job"})
    r = await c.get("/jobs")
    assert r.status_code == 200
    assert "A's job" in r.text and "B's job" not in r.text


@pytest.mark.anyio
async def test_apply_pack_list_only_own(two_users):
    c, *_ = two_users
    r = await c.get("/jobs/apply-packs")
    assert r.status_code == 200 and "B's job" not in r.text


@pytest.mark.anyio
async def test_cleanup_only_touches_own_jobs(two_users):
    c, db, a, b, job_id, _ = two_users
    await c.post("/jobs/cleanup/preview", json={})
    await c.request("DELETE", "/jobs/cleanup", json={})
    assert await db.jobs.count_documents({"_id": ObjectId(job_id)}) == 1


# ── CV ───────────────────────────────────────────────────────────────────────


@pytest.mark.anyio
async def test_cv_endpoints_are_self_scoped(two_users):
    c, db, a, b, _, _ = two_users
    me = await c.get("/cv/me")
    # A has no CV: an empty 200 (not a 404), and nothing of B's
    assert me.status_code == 200 and "B private CV" not in me.text
    assert me.json() == {"filename": None, "uploaded_at": None, "structured": None}
    await c.delete("/cv/me")
    assert (await db.users.find_one({"_id": b["_id"]}))["cv"][
        "raw_text"
    ] == "B private CV"


@pytest.mark.anyio
async def test_master_cv_accept_writes_only_own_doc(two_users):
    c, db, a, b, _, _ = two_users
    await c.post("/users/cv/skills", json={"category": "Other", "items": ["Docker"]})
    b_doc = await db.users.find_one({"_id": b["_id"]})
    assert "Docker" not in str(b_doc.get("cv"))


# ── skill overrides ──────────────────────────────────────────────────────────


@pytest.mark.anyio
async def test_skill_overrides_are_per_user(two_users):
    c, db, a, b, _, current = two_users
    assert (await c.get("/users/skill-overrides")).json() == {"overrides": []}

    await c.post("/users/skill-overrides", json={"skill": "Go", "context": "A uses Go"})
    await c.delete("/users/skill-overrides/rust")  # B's key, from A's session
    b_doc = await db.users.find_one({"_id": b["_id"]})
    assert b_doc["skill_overrides"] == {"rust": "B uses Rust daily"}

    current["user"] = b
    got = (await c.get("/users/skill-overrides")).json()["overrides"]
    assert got == [{"skill": "rust", "context": "B uses Rust daily"}]


@pytest.mark.anyio
async def test_skill_override_with_dot_round_trips(two_users):
    c, *_ = two_users
    await c.post(
        "/users/skill-overrides", json={"skill": "Node.js", "context": "daily"}
    )
    got = (await c.get("/users/skill-overrides")).json()["overrides"]
    assert got == [{"skill": "node.js", "context": "daily"}]


@pytest.mark.anyio
async def test_skill_override_with_dot_deletes_cleanly(two_users):
    c, db, a, *_ = two_users
    await c.post(
        "/users/skill-overrides", json={"skill": "Node.js", "context": "daily"}
    )
    await c.post("/users/skill-overrides", json={"skill": "Go", "context": "weekly"})
    await c.delete("/users/skill-overrides/Node.js")
    assert (await db.users.find_one({"_id": a["_id"]}))["skill_overrides"] == {
        "go": "weekly"
    }


@pytest.mark.anyio
async def test_accepted_fact_reaches_rating_prompt(two_users):
    """Accept on a chat fact card = POST /users/skill-overrides; rating reads it."""
    from services.rating import _build_overrides_block

    c, db, a, *_ = two_users
    await c.post(
        "/users/skill-overrides",
        json={"skill": "Kafka", "context": "I used Kafka at Acme for 2 years"},
    )
    block = _build_overrides_block(await db.users.find_one({"_id": a["_id"]}))
    assert "kafka: I used Kafka at Acme for 2 years" in block


@pytest.mark.anyio
async def test_cleanup_delete_is_not_read_as_a_job_id(two_users):
    """DELETE /jobs/cleanup must reach the cleanup route, not DELETE /jobs/{job_id}."""
    c, db, a, b, job_id, _ = two_users
    r = await c.request("DELETE", "/jobs/cleanup", json={"filter_type": "unrated"})
    assert r.status_code == 200 and "deleted" in r.json()
    assert (
        await db.jobs.count_documents({"_id": ObjectId(job_id)}) == 1
    )  # B's job untouched
