"""AUDIT T14 and T18: the template upload route, the data export, and a project added
from chat reaching the next pack (#97). Real routes, no model call."""

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from core import rate_limit
from deps import get_current_user
from routes import users
from services import apply_pack as ap

pytestmark = pytest.mark.anyio

FORBIDDEN = (
    "\\documentclass{article}\\begin{document}NAME_PLACEHOLDER "
    "\\input{/etc/passwd}\\end{document}"
)


@pytest.fixture
async def account(mongo_db):
    rate_limit._hits.clear()
    me = {
        "_id": ObjectId(),
        "email": "riley@example.com",
        "name": "Riley",
        "password_hash": "HASH-SECRET",
        "mfa": {"secret": "MFA-SECRET"},
        "cv": {"structured": {"name": "Riley"}, "raw_text": "Riley CV"},
        "skill_overrides": {},
    }
    await mongo_db.users.insert_one(dict(me))
    app = FastAPI()
    app.include_router(users.router)
    app.dependency_overrides[get_current_user] = lambda: me
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield client, mongo_db, me


async def test_a_forbidden_template_upload_is_refused_and_not_saved(account):
    client, db, me = account
    for send in (
        {"json": {"tex": FORBIDDEN}},
        {"files": {"file": ("evil.tex", FORBIDDEN.encode())}},
    ):
        r = await client.put("/users/cv-latex-template", **send)
        assert r.status_code == 400 and "disallowed" in r.json()["detail"]
    saved = await db.users.find_one({"_id": me["_id"]})
    assert "cv_latex_template" not in saved


async def test_export_holds_only_my_data_and_no_secrets(account):
    client, db, me = account
    mine, theirs = str(me["_id"]), str(ObjectId())
    both = {
        "ratings": {mine: {"score": 8}, theirs: {"score": 2, "verdict": "OTHER-NOTE"}},
        "job_threads": {mine: [{"content": "my question"}], theirs: ["OTHER-CHAT"]},
    }
    await db.jobs.insert_many(
        [
            {"crawled_by": mine, "url_hash": "a", "title": "My job", **both},
            {"crawled_by": theirs, "url_hash": "b", "title": "OTHER-JOB"},
        ]
    )
    r = await client.get("/users/data-export")
    assert r.status_code == 200
    assert [j["title"] for j in r.json()["jobs"]] == ["My job"]
    assert r.json()["jobs"][0]["score"] == 8 and "my question" in r.text
    for leak in ("OTHER-", theirs, "HASH-SECRET", "MFA-SECRET", "password"):
        assert leak not in r.text, leak


async def test_a_project_added_from_chat_reaches_the_next_pack(account):
    client, db, me = account
    r = await client.post(
        "/users/cv/projects",
        json={"name": "Weatherly", "technologies": ["Rust", "Kafka"]},
    )
    assert r.status_code == 200
    fresh = await db.users.find_one({"_id": me["_id"]})
    assert "Weatherly [Rust, Kafka]" in ap._format_master_cv(fresh)


async def test_projects_saved_before_the_fix_get_their_technologies_back(mongo_db):
    from services.cv_parser import backfill_project_tech

    old = {"name": "Weatherly", "technologies": ["Rust"]}
    kept = {"name": "Other", "tech": ["Go"]}
    await mongo_db.users.insert_one({"cv": {"structured": {"projects": [old, kept]}}})
    assert await backfill_project_tech(mongo_db) == 1
    assert await backfill_project_tech(mongo_db) == 0
    projects = (await mongo_db.users.find_one())["cv"]["structured"]["projects"]
    assert projects == [{"name": "Weatherly", "tech": ["Rust"]}, kept]
