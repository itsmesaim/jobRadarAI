"""Search follows the switched-on country cards and the level."""

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from deps import get_current_user
from routes import crawler
from services import jobsapi_indeed_crawler as indeed
from services import jooble_crawler as jooble

USER = {"primary_role": "Developer", "key_skills": ["Python"]}


@pytest.mark.parametrize("module", [indeed, jooble])
def test_early_levels_add_the_word_to_role_terms(module):
    for level in ("intern", "graduate"):
        terms = module._build_search_terms({**USER, "experience_level": level})
        assert terms[:2] == [f"{level} Developer", f"{level} Developer Python"]


@pytest.mark.parametrize("module", [indeed, jooble])
def test_other_levels_leave_terms_alone(module):
    for level in ("junior", "mid", "senior", None):
        terms = module._build_search_terms({**USER, "experience_level": level})
        assert terms[0] == "Developer"


def test_country_codes_for_card_countries():
    cases = {
        "United Kingdom": "gb",
        "United Arab Emirates": "ae",
        "Saudi Arabia": "sa",
        "Doha Qatar": "qa",
        "Pune India": "in",
        "United States": "us",
    }
    assert {k: indeed._detect_country_code(k) for k in cases} == cases


@pytest.mark.anyio
async def test_search_with_every_card_off_is_refused_and_not_charged(mongo_db):
    uid = ObjectId()
    card = {"country": "India", "cities": [], "active": False}
    await mongo_db.users.insert_one({"_id": uid, "markets": [card]})
    app = FastAPI()
    app.include_router(crawler.router)

    async def current():
        return await mongo_db.users.find_one({"_id": uid})

    app.dependency_overrides[get_current_user] = current
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as c:
        r = await c.post("/crawler/search")
    assert r.status_code == 400
    assert "Switch on at least one country" in r.json()["detail"]
    assert "usage" not in await mongo_db.users.find_one({"_id": uid})


def test_crawlers_read_only_the_cards():
    import inspect

    from services import jsearch_crawler

    for module in (indeed, jooble, jsearch_crawler):
        source = inspect.getsource(module)
        assert "preferred_locations" not in source and "search_locations(" in source
