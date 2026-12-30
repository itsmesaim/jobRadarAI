"""A failed AI call must not use up the user's daily allowance.

Covers the CV upload route (parse fails) and the job chat route (the model
gives no reply), through the real HTTP routes on the test database.
"""

from datetime import datetime, timezone

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from config import settings
from core import rate_limit
from deps import get_current_user
from routes import cv as cv_routes
from routes import jobs as jobs_routes


@pytest.fixture
async def client(mongo_db, monkeypatch):
    rate_limit._hits.clear()
    monkeypatch.setattr(settings, "admin_email", "admin@example.com")
    monkeypatch.setattr(settings, "free_cv_upload_limit", 3)
    monkeypatch.setattr(settings, "free_chat_message_limit", 5)
    monkeypatch.setattr(settings, "free_daily_token_limit", 0)
    monkeypatch.setattr(settings, "free_monthly_token_limit", 0)
    user = {"_id": ObjectId(), "email": "r@example.com", "name": "R"}
    await mongo_db.users.insert_one(user)

    async def current_user():
        return await mongo_db.users.find_one({"_id": user["_id"]})

    app = FastAPI()
    app.include_router(cv_routes.router)
    app.include_router(jobs_routes.router)
    app.dependency_overrides[get_current_user] = current_user
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        yield c, mongo_db, user


async def _usage(db, user, field):
    doc = await db.users.find_one({"_id": user["_id"]})
    return int((doc.get("usage") or {}).get(field, 0) or 0)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "error", [ValueError("Could not read file"), RuntimeError("429")]
)
async def test_failed_cv_parse_is_refunded(client, monkeypatch, error):
    c, db, user = client

    async def boom(*a, **k):
        raise error

    monkeypatch.setattr(cv_routes, "process_cv", boom)
    r = await c.post(
        "/cv/upload", files={"file": ("cv.txt", b"Jordan Quill CV", "text/plain")}
    )
    assert r.status_code in (422, 503)
    assert await _usage(db, user, "cv_uploads") == 0


@pytest.mark.anyio
async def test_successful_cv_parse_counts(client, monkeypatch):
    c, db, user = client

    async def ok(*a, **k):
        return "raw", {"name": "Jordan", "skills": ["Python"]}

    monkeypatch.setattr(cv_routes, "process_cv", ok)
    r = await c.post(
        "/cv/upload", files={"file": ("cv.txt", b"Jordan Quill CV", "text/plain")}
    )
    assert r.status_code == 201
    assert await _usage(db, user, "cv_uploads") == 1


async def _job(db, user):
    uid = str(user["_id"])
    res = await db.jobs.insert_one(
        {
            "crawled_by": uid,
            "title": "Analyst",
            "full_text": "x" * 300,
            "ratings": {uid: {"score": 7}},
        }
    )
    return str(res.inserted_id)


@pytest.mark.anyio
@pytest.mark.parametrize("failed", [True, False])
async def test_chat_slot_refunded_only_on_failure(client, monkeypatch, failed):
    c, db, user = client
    job_id = await _job(db, user)

    async def reply(**k):
        return {
            "refuse": False,
            "reply": "x",
            "answers": [],
            **({"failed": True} if failed else {}),
        }

    monkeypatch.setattr("services.job_chat.reply_to_job_chat", reply)
    r = await c.post(f"/jobs/{job_id}/chat", json={"message": "Should I apply?"})
    assert r.status_code == 200
    assert await _usage(db, user, "chat_messages") == (0 if failed else 1)


@pytest.mark.anyio
async def test_chat_crash_is_refunded(client, monkeypatch):
    c, db, user = client
    job_id = await _job(db, user)

    async def crash(**k):
        raise RuntimeError("provider down")

    monkeypatch.setattr("services.job_chat.reply_to_job_chat", crash)
    with pytest.raises(RuntimeError):
        await c.post(f"/jobs/{job_id}/chat", json={"message": "Should I apply?"})
    assert await _usage(db, user, "chat_messages") == 0


@pytest.mark.anyio
async def test_free_replies_do_not_count(client):
    c, db, user = client
    job_id = await _job(db, user)
    for msg in ("hi", "I also know Tableau", "Write me a cover letter"):
        assert (
            await c.post(f"/jobs/{job_id}/chat", json={"message": msg})
        ).status_code == 200
    assert await _usage(db, user, "chat_messages") == 0


@pytest.mark.anyio
async def test_chat_limit_blocks_with_clear_message(client, monkeypatch):
    c, db, user = client
    job_id = await _job(db, user)
    await db.users.update_one(
        {"_id": user["_id"]},
        {
            "$set": {
                "usage.chat_messages": 5,
                "usage.last_reset": datetime.now(timezone.utc),
            }
        },
    )
    monkeypatch.setattr(settings, "free_chat_message_limit", 5)
    r = await c.post(f"/jobs/{job_id}/chat", json={"message": "Should I apply?"})
    assert r.status_code == 429 and "chat limit" in r.json()["detail"]


@pytest.mark.anyio
async def test_two_uploads_at_once_read_the_cv_once_and_charge_once(
    client, monkeypatch
):
    import asyncio

    c, db, user = client
    calls = []

    async def slow(*a, **k):
        calls.append(1)
        await asyncio.sleep(0.4)
        return "raw", {"name": "Jordan", "skills": ["Python"]}

    monkeypatch.setattr(cv_routes, "process_cv", slow)
    files = {"file": ("cv.txt", b"Jordan Quill CV", "text/plain")}
    a, b = await asyncio.gather(
        c.post("/cv/upload", files=files), c.post("/cv/upload", files=files)
    )
    assert sorted([a.status_code, b.status_code]) == [201, 409]
    assert "already being read" in (a if a.status_code == 409 else b).json()["detail"]
    assert len(calls) == 1 and await _usage(db, user, "cv_uploads") == 1


@pytest.mark.anyio
@pytest.mark.parametrize(
    "error", [ValueError("bad file"), RuntimeError("provider down")]
)
async def test_the_upload_lock_is_released_after_a_failed_read(
    client, monkeypatch, error
):
    c, db, user = client

    async def boom(*a, **k):
        raise error

    monkeypatch.setattr(cv_routes, "process_cv", boom)
    files = {"file": ("cv.txt", b"Jordan Quill CV", "text/plain")}
    assert (await c.post("/cv/upload", files=files)).status_code in (422, 503)

    async def ok(*a, **k):
        return "raw", {"name": "Jordan", "skills": ["Python"]}

    monkeypatch.setattr(cv_routes, "process_cv", ok)
    assert (
        await c.post("/cv/upload", files=files)
    ).status_code == 201  # not stuck behind a 409
    assert (
        await c.post("/cv/upload", files=files)
    ).status_code == 201  # and released after success too


@pytest.mark.anyio
@pytest.mark.parametrize(
    "empty",
    [{}, {"name": "Notes", "skills": [{"category": "Other", "items": []}]}],
)
async def test_a_file_with_no_cv_content_keeps_the_old_cv(client, monkeypatch, empty):
    """G1, #70: no roles, no skills and no projects is not a CV."""
    c, db, user = client
    old = {"raw_text": "old", "structured": {"skills": ["Go"]}}
    await db.users.update_one({"_id": user["_id"]}, {"$set": {"cv": old}})

    async def parsed(*a, **k):
        return "shopping list", empty

    monkeypatch.setattr(cv_routes, "process_cv", parsed)
    r = await c.post(
        "/cv/upload", files={"file": ("cv.txt", b"eggs, milk", "text/plain")}
    )
    assert r.status_code == 422 and "no roles" in r.json()["detail"]
    assert (await db.users.find_one({"_id": user["_id"]}))["cv"] == old
    assert await _usage(db, user, "cv_uploads") == 0


@pytest.mark.anyio
@pytest.mark.parametrize("part", ["experience", "projects", "skills"])
async def test_one_kind_of_content_is_enough(client, monkeypatch, part):
    c, _, _ = client
    value = ["Python"] if part == "skills" else [{"title": "Dev", "name": "App"}]

    async def parsed(*a, **k):
        return "raw", {part: value}

    monkeypatch.setattr(cv_routes, "process_cv", parsed)
    r = await c.post("/cv/upload", files={"file": ("cv.txt", b"x", "text/plain")})
    assert r.status_code == 201, r.text
