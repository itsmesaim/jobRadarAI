"""Saving settings and asking for a model cost money or send mail: a bot must not loop them."""

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from core import rate_limit
from deps import get_current_user
from routes import users as users_routes


@pytest.fixture
async def api(mongo_db, monkeypatch):
    uid = ObjectId()
    await mongo_db.users.insert_one({"_id": uid, "email": "u@example.com", "name": "U"})
    cleaned: list[str] = []

    async def fake_clean(raw, purpose, user_id=None):
        cleaned.append(raw)
        return "cleaned"

    monkeypatch.setattr(users_routes, "clean_candidate_text", fake_clean)
    rate_limit._hits.clear()

    async def current():
        return await mongo_db.users.find_one({"_id": uid})

    app = FastAPI()
    app.include_router(users_routes.router)
    app.dependency_overrides[get_current_user] = current
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as c:
        yield c, mongo_db, uid, cleaned
    rate_limit._hits.clear()


@pytest.mark.anyio
async def test_saving_preferences_is_rate_limited(api):
    c, *_ = api
    codes = [
        (await c.patch("/users/preferences", json={})).status_code for _ in range(21)
    ]
    assert codes == [200] * 20 + [429]


@pytest.mark.anyio
async def test_model_requests_are_rate_limited(api):
    c, *_ = api
    body = {"requested_model": "some-model"}
    codes = [
        (await c.post("/users/rating-model-request", json=body)).status_code
        for _ in range(4)
    ]
    assert codes == [200] * 3 + [429]


@pytest.mark.anyio
async def test_oversized_text_is_refused_before_any_model_call(api):
    c, _, _, cleaned = api
    for body in ({"about_me": "x" * 5001}, {"about_me_from_cv": "x" * 5001}):
        assert (await c.patch("/users/preferences", json=body)).status_code == 422
    for body in (
        {"requested_model": "m" * 101},
        {"requested_model": "m", "note": "x" * 501},
    ):
        r = await c.post("/users/rating-model-request", json=body)
        assert r.status_code == 422
    assert cleaned == []


def test_a_long_cv_summary_is_trimmed_so_settings_can_still_save():
    from routes.cv import _autofill_preferences_from_cv

    fields = _autofill_preferences_from_cv({"summary": "x" * 9000})
    assert len(fields["about_me_from_cv"]) == 5000
