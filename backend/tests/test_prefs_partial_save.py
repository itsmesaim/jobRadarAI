"""A preferences save changes only the fields it sends: a partial or simultaneous save must
not empty the other lists."""

import asyncio

import pytest
from bson import ObjectId
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from deps import get_current_user
from routes import users as users_routes

pytestmark = pytest.mark.anyio
UID = ObjectId()
SAVED = {
    "primary_role": "Engineer",
    "key_skills": ["Python"],
    "secondary_roles": ["Developer"],
    "ats_boards": ["greenhouse:stripe"],
    "avoid_industries": ["Gambling"],
    "showcase_projects": ["Alpha"],
    "reminder_hours": [9],
    "about_me": "keep me",
}


@pytest.fixture
async def api(mongo_db):
    await mongo_db.users.insert_one({"_id": UID, "email": "a@example.com", **SAVED})
    app = FastAPI()
    app.include_router(users_routes.router)

    async def signed_in():
        return await mongo_db.users.find_one({"_id": UID})

    app.dependency_overrides[get_current_user] = signed_in
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:

        async def saved():
            return await mongo_db.users.find_one({"_id": UID})

        yield c, saved


async def test_a_partial_save_keeps_everything_else(api):
    c, saved = api
    r = await c.patch(
        "/users/preferences", json={"rating_provider": "", "rating_model": ""}
    )
    assert r.status_code == 200, r.text
    after = await saved()
    assert {k: after[k] for k in SAVED} == SAVED


async def test_a_sent_empty_list_still_empties_it(api):
    c, saved = api
    await c.patch("/users/preferences", json={"ats_boards": []})
    after = await saved()
    assert after["ats_boards"] == [] and after["key_skills"] == ["Python"]


async def test_two_saves_at_the_same_moment_both_land(api):
    c, saved = api
    out = await asyncio.gather(
        c.patch("/users/preferences", json={"key_skills": ["Python", "Go"]}),
        c.patch("/users/preferences", json={"ats_boards": ["lever:acme"]}),
    )
    assert [r.status_code for r in out] == [200, 200]
    after = await saved()
    assert after["key_skills"] == ["Python", "Go"]
    assert after["ats_boards"] == ["lever:acme"]
