"""The name and location printed on a CV can be corrected in Settings."""

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from core import rate_limit
from deps import get_current_user
from routes import cv, users
from services.cv_latex_boilerplate import _contact_line
from services.data_reset import KEEP

PARSED = {
    "name": "Rley Tstr",
    "location": "Dubln",
    "email": "r@example.com",
    "skills": [{"category": "Backend", "items": ["Python"]}],
}


@pytest.fixture
async def api(mongo_db, monkeypatch):
    rate_limit._hits.clear()
    res = await mongo_db.users.insert_one(
        {"email": "r@example.com", "name": "Riley", "cv": {"structured": dict(PARSED)}}
    )

    async def current():
        return await mongo_db.users.find_one({"_id": res.inserted_id})

    async def read(*a, **k):
        return "text", dict(PARSED)

    monkeypatch.setattr(cv, "process_cv", read)
    app = FastAPI()
    app.include_router(users.router)
    app.include_router(cv.router)
    app.dependency_overrides[get_current_user] = current
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://t"
    ) as client:
        yield client, current


async def _shown(client):
    got = (await client.get("/users/preferences")).json()
    return got["name"], got["cv_location"]


@pytest.mark.anyio
async def test_settings_show_what_the_cv_prints(api):
    client, _ = api
    assert await _shown(client) == ("Rley Tstr", "Dubln")


@pytest.mark.anyio
async def test_an_edit_reaches_the_account_and_the_cv(api):
    client, current = api
    res = await client.patch("/users/preferences", json={"name": " Riley Tester "})
    assert res.status_code == 200
    res = await client.patch(
        "/users/preferences", json={"cv_location": "Dublin, Ireland"}
    )
    assert res.status_code == 200
    assert await _shown(client) == ("Riley Tester", "Dublin, Ireland")
    user = await current()
    assert user["name"] == user["cv"]["structured"]["name"] == "Riley Tester"
    assert "Dublin, Ireland" in _contact_line(user)
    assert user["cv"]["structured"]["skills"] == PARSED["skills"]


@pytest.mark.anyio
async def test_a_new_cv_does_not_undo_the_edit(api):
    client, current = api
    await client.patch(
        "/users/preferences", json={"name": "Riley Tester", "cv_location": ""}
    )
    res = await client.post(
        "/cv/upload", files={"file": ("cv.txt", b"my cv text " * 20, "text/plain")}
    )
    assert res.status_code == 201, res.text
    assert await _shown(client) == ("Riley Tester", "")
    assert "Dubln" not in _contact_line(await current())


@pytest.mark.anyio
async def test_it_works_before_there_is_a_cv(api, mongo_db):
    client, current = api
    await mongo_db.users.update_one({}, {"$unset": {"cv": ""}})
    assert await _shown(client) == ("Riley", "")
    await client.patch(
        "/users/preferences", json={"name": "Sam", "cv_location": "Cork"}
    )
    assert await _shown(client) == ("Sam", "Cork")
    assert "cv" not in await current()  # a half-made CV would look like an uploaded one


@pytest.mark.anyio
@pytest.mark.parametrize(
    "sent",
    [
        {"name": " "},
        {"name": "R"},
        {"name": "x" * 81},
        {"name": "Riley\u202egnp"},
        {"name": "12345"},
        {"cv_location": "x" * 101},
        {"cv_location": "Dublin\u0000"},
    ],
)
async def test_a_value_that_cannot_be_printed_is_refused(api, sent):
    client, current = api
    before = await current()
    res = await client.patch("/users/preferences", json=sent)
    assert res.status_code == 422 and isinstance(res.json()["detail"], str)
    assert await current() == before


@pytest.mark.anyio
async def test_other_saves_leave_the_name_alone(api):
    client, current = api
    await client.patch("/users/preferences", json={"nationality": "Irish"})
    user = await current()
    assert user["name"] == "Riley" and "contact_edits" not in user


def test_a_data_reset_drops_the_location():
    assert "contact_edits" not in KEEP


# ── the data page ───────────────────────────────────────────────────────────


@pytest.mark.anyio
async def test_the_data_page_counts_the_list_like_the_jobs_page(api, mongo_db):
    client, current = api
    uid = str((await current())["_id"])
    await mongo_db.users.update_one({}, {"$set": {"experience_level": "junior"}})
    await mongo_db.jobs.insert_many(
        [
            {"crawled_by": uid, "title": "Engineer", "source": "lever", "url_hash": "1"},
            {"crawled_by": uid, "title": "Engineer 2", "source": "lever", "url_hash": "2",
             f"hidden_{uid}": True},
            {"crawled_by": uid, "title": "Principal Engineer", "source": "lever",
             "url_hash": "3", "level_reason": "x"},
        ]
    )  # fmt: skip
    from routes import crawler

    on_list = (await crawler.crawl_status(user=await current()))["my_jobs"]
    jobs = (await client.get("/users/data-summary")).json()["jobs"]
    assert jobs["listed"] == on_list
    assert jobs["total"] == 3 and jobs["listed"] + jobs["hidden"] == 3


@pytest.mark.anyio
async def test_the_data_page_has_no_raw_paths(api):
    client, _ = api
    note = (await client.get("/users/data-summary")).json()["legal_note"]
    assert "(/" not in note and "Privacy Policy" in note


@pytest.mark.anyio
async def test_the_browser_keeps_no_copy_of_the_cv_picture(api, monkeypatch):
    from services import cv_preview

    monkeypatch.setattr(cv_preview, "render_preview", lambda *a: (b"png", False))
    client, _ = api
    res = await client.get("/users/cv-preview")
    assert res.headers["cache-control"] == "no-store"
