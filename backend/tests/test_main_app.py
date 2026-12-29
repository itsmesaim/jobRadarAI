"""AUDIT T8: the real app never started in a test, and start-up deletes jobs."""

import importlib

import dotenv
import httpx
import pytest

from config import settings

pytestmark = pytest.mark.anyio


@pytest.fixture
def real_app(mongo_db, monkeypatch):
    """main.py with no .env read, no timer and no model probe."""
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setattr(settings, "jwt_secret", "x1" * 32)
    main = importlib.import_module("main")
    started = []
    monkeypatch.setattr(main, "start_scheduler", lambda: started.append(1))
    monkeypatch.setattr(main, "shutdown_scheduler", lambda: None)
    monkeypatch.setattr("services.model_health.start_background_check", lambda: None)
    return main, mongo_db, started


async def test_app_starts_answers_and_has_every_router(real_app):
    main, _, started = real_app
    async with main.app.router.lifespan_context(main.app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main.app), base_url="http://test"
        ) as client:
            assert (await client.get("/health")).json() == {"status": "healthy"}
    assert started == [1]
    paths = set(main.app.openapi()["paths"])
    for prefix in (
        "/auth/",
        "/cv/",
        "/crawler/",
        "/jobs",
        "/users/",
        "/calibration",
        "/support",
        "/announcements",
    ):
        assert any(prefix in p for p in paths), prefix


async def test_start_up_deletes_only_ownerless_jobs_and_copies(real_app):
    main, db, _ = real_app
    rows = [
        {"title": "no owner"},
        {"title": "null owner", "crawled_by": None},
        {"title": "empty owner", "crawled_by": ""},
        {"title": "older copy", "crawled_by": "u1", "url_hash": "h"},
        {"title": "newer copy", "crawled_by": "u1", "url_hash": "h"},
        {"title": "same link, other user", "crawled_by": "u2", "url_hash": "h"},
        {"title": "saved", "crawled_by": "u1", "url_hash": "s", "status_u1": "SAVED"},
    ]
    for row in rows:  # one by one, so the ids rise in this order
        await db.jobs.insert_one(row)
    async with main.app.router.lifespan_context(main.app):
        # connect_to_mongo made a new client; the fixture's `db` still reads the same data
        left = {j["title"] async for j in db.jobs.find()}
        indexes = await db.jobs.index_information()
    assert left == {"newer copy", "same link, other user", "saved"}
    assert "uniq_user_url_hash" in indexes
