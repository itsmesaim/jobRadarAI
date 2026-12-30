"""Batch 3: limits on what a user types (G4, G5), the default timezone (G14, #115) and the
message for a password-protected PDF."""

import fitz
import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from core import rate_limit
from deps import get_current_user
from routes import jobs, users
from routes.cv import _autofill_preferences_from_cv
from services.cv_parser import extract_text_from_pdf
from services.settings_limits import LISTS, TEXT, role_problem


@pytest.mark.parametrize(
    "role",
    [
        "C++ Developer", "C# Engineer", ".NET Developer", "ASP.NET/C# Developer",
        "Node.js/React Developer", "UI/UX Designer", "R&D Manager", "مهندس برمجيات",
        "Développeur", "می\u200cشود engineer",
    ],
)  # fmt: skip
def test_real_titles_pass(role):
    assert role_problem(role) is None


@pytest.mark.parametrize(
    "role",
    [
        "123", "+++", "Developer 🚀", "1\ufe0f\u20e3 dev", "https://evil.test/x",
        "www.jobs.test", "cheap-pills.com", "bit.ly/abc", "a\x00b", "dev\u202egnp",
        "two\nlines",
    ],
)  # fmt: skip
def test_non_titles_are_refused(role):
    assert role_problem(role)


@pytest.fixture
async def api(mongo_db):
    rate_limit._hits.clear()
    uid = ObjectId()
    await mongo_db.users.insert_one({"_id": uid, "email": "a@b.co"})

    async def current():
        return await mongo_db.users.find_one({"_id": uid})

    app = FastAPI()
    app.include_router(users.router)
    app.include_router(jobs.router)
    app.dependency_overrides[get_current_user] = current
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as c:
        yield c, mongo_db, uid


async def _save(c, **patch):
    return await c.patch("/users/preferences", json=patch)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "field", [f for f in TEXT if not f.startswith(("rating", "apply", "cv_"))]
)
async def test_every_text_setting_has_a_limit(api, field):
    c, db, uid = api
    res = await _save(c, **{field: "a" * (TEXT[field][1] + 1)})
    assert res.status_code == 422 and "limit is" in res.json()["detail"]
    assert field not in await db.users.find_one({"_id": uid})


@pytest.mark.anyio
@pytest.mark.parametrize("field", list(LISTS))
async def test_every_list_setting_limits_length_and_count(api, field):
    c, db, uid = api
    _, limit, count = LISTS[field]
    assert (await _save(c, **{field: ["a" * (limit + 1)]})).status_code == 422
    res = await _save(c, **{field: [f"a{i}" for i in range(count + 1)]})
    assert res.status_code == 422 and str(count) in res.json()["detail"]
    assert field not in await db.users.find_one({"_id": uid})


@pytest.mark.anyio
async def test_saved_values_over_the_limit_are_kept_and_block_nothing(api):
    c, db, uid = api
    old = {
        "primary_role": "x" * 200,
        "secondary_roles": ["y" * 200],
        "key_skills": [f"s{i}" for i in range(50)],
        "nationality": "n" * 200,
    }
    await db.users.update_one({"_id": uid}, {"$set": old})
    got = (await c.get("/users/preferences")).json()
    # another field, then the row holding the old values sent back with one change
    assert (await _save(c, avoid_industries=["Gambling"])).status_code == 200
    res = await _save(
        c,
        primary_role=got["primary_role"],
        secondary_roles=[*got["secondary_roles"], "Data Analyst"],
    )
    assert res.status_code == 200, res.text
    assert (await _save(c, key_skills=got["key_skills"][1:])).status_code == 200
    user = await db.users.find_one({"_id": uid})
    assert user["primary_role"] == old["primary_role"]
    assert user["nationality"] == old["nationality"]
    assert len(user["key_skills"]) == 49


@pytest.mark.anyio
async def test_a_long_city_is_refused_not_cut(api):
    c, db, uid = api
    card = {"country": "Ireland", "cities": ["c" * 61]}
    res = await _save(c, markets=[card])
    assert res.status_code == 422 and "61 characters" in res.json()["detail"]
    await db.users.update_one({"_id": uid}, {"$set": {"markets": [card]}})
    assert (await _save(c, markets=[card])).status_code == 200  # saved already
    assert (await db.users.find_one({"_id": uid}))["markets"][0]["cities"] == ["c" * 61]


@pytest.mark.anyio
async def test_skill_override_and_chat_refuse_long_text(api):
    c, db, uid = api
    res = await c.post(
        "/users/skill-overrides", json={"skill": "a", "context": "c" * 501}
    )
    assert res.status_code == 422
    job = ObjectId()
    await db.jobs.insert_one({"_id": job, "crawled_by": str(uid), "title": "Dev"})
    res = await c.post(f"/jobs/{job}/chat", json={"message": "m" * 4001})
    assert res.status_code == 422 and "4001" in res.json()["detail"]


@pytest.mark.anyio
async def test_the_browser_timezone_fills_only_an_empty_one(api):
    c, db, uid = api

    async def send(zone):
        return (
            await c.post("/users/timezone-default", json={"timezone": zone})
        ).status_code

    assert await send("Mars/Base") == 422
    assert await send("Asia/Kolkata") == 204
    assert await send("Europe/Dublin") == 204
    assert (await db.users.find_one({"_id": uid}))["timezone"] == "Asia/Kolkata"


def test_cv_autofill_leaves_out_a_title_that_would_be_refused():
    long = {"experience": [{"title": "t" * 81}]}
    assert "primary_role" not in _autofill_preferences_from_cv(long, {})
    ok = {"experience": [{"title": "Backend Developer"}]}
    assert _autofill_preferences_from_cv(ok, {})["primary_role"] == "Backend Developer"


def test_a_password_protected_pdf_says_so_plainly():
    doc = fitz.open()
    doc.new_page().insert_text((72, 72), "secret")
    data = doc.tobytes(encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="pw", owner_pw="pw")
    with pytest.raises(ValueError, match="password protected"):
        extract_text_from_pdf(data)
