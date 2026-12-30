"""Smaller cases found in review."""

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from deps import get_current_user
from routes import crawler
from services import ats_boards_crawler as ats
from services import job_match
from services import jooble_crawler as jooble
from services import markets as m
from tests.test_abuse_limits import api  # noqa: F401  (fixture)


def _terms(module, user):
    """Search terms from a module: job_match (JSearch) or the Jooble crawler."""
    fn = getattr(module, "build_search_terms", None) or module._build_search_terms
    return fn(user)


@pytest.mark.parametrize("module", [job_match, jooble])
def test_the_level_word_is_not_doubled(module):
    terms = _terms(
        module, {"primary_role": "Graduate Engineer", "experience_level": "graduate"}
    )
    assert terms[0] == "Graduate Engineer"


COUNTRY_NAMES = [
    "Spain",
    "France",
    "Italy",
    "Poland",
    "Norway",
    "Sweden",
    "Japan",
    "Brazil",
    "Chile",
    "Egypt",
]


def test_a_long_visa_text_is_not_cut():
    text = (
        "EU citizen by marriage, no restrictions, spouse of an EU national in Ireland"
    )
    cards = m.markets_of({"preferred_locations": ["Dublin Ireland"], "visa_type": text})
    assert cards[0]["visa_type"] == text


def test_trimmed_old_locations_are_named():
    places = COUNTRY_NAMES[:10]
    cities = [f"{c} Ireland" for c in "ABCDEFG"]
    assert m.dropped_from_legacy({"preferred_locations": places}) == COUNTRY_NAMES[8:10]
    assert m.dropped_from_legacy({"preferred_locations": cities}) == [
        "F Ireland",
        "G Ireland",
    ]
    assert m.dropped_from_legacy({"markets": [], "preferred_locations": places}) == []


@pytest.mark.anyio
async def test_preferences_report_what_was_trimmed(api):  # noqa: F811
    c, db, uid, _ = api
    places = COUNTRY_NAMES[:9]
    await db.users.update_one({"_id": uid}, {"$set": {"preferred_locations": places}})
    got = (await c.get("/users/preferences")).json()
    assert got["locations_left_out"] == COUNTRY_NAMES[8:9]


def test_percent_is_not_allowed_in_a_board_name():
    assert ats.parse_ats_board("greenhouse:a%2fb") is None


def _board_site(monkeypatch, status):
    real = httpx.AsyncClient

    def handler(request):
        return httpx.Response(status, json={"jobs": []})

    monkeypatch.setattr(
        ats.httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(handler), **kw),
    )


@pytest.mark.anyio
async def test_a_company_with_no_openings_can_be_added(monkeypatch):
    _board_site(monkeypatch, 200)
    ok, openings, message = await ats.check_board("greenhouse:acme")
    assert (ok, openings) == (True, 0) and "0 open jobs" in message


@pytest.mark.anyio
async def test_a_missing_company_is_still_refused(monkeypatch):
    _board_site(monkeypatch, 404)
    for entry in ("greenhouse:nope", "lever:nope", "ashby:nope"):
        ok, _, message = await ats.check_board(entry)
        assert not ok and "Check the link" in message


@pytest.mark.anyio
async def test_all_countries_off_searches_nothing_not_even_own_boards(mongo_db, monkeypatch):
    uid = ObjectId()
    card = {"country": "India", "cities": [], "active": False}
    await mongo_db.users.insert_one(
        {"_id": uid, "markets": [card], "ats_boards": ["greenhouse:acme"]}
    )
    ran = []

    async def quiet(user, **kw):
        ran.append(1)
        return {"found": 0, "stored": 0, "skipped": 0, "errors": []}

    for name in ("jooble", "ats_boards", "jsearch"):
        monkeypatch.setattr(crawler, f"crawl_jobs_for_user_{name}", quiet)
    app = FastAPI()
    app.include_router(crawler.router)

    async def current():
        return await mongo_db.users.find_one({"_id": uid})

    app.dependency_overrides[get_current_user] = current
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as c:
        r = await c.post("/crawler/search")
    # Boards are filtered by country too, so the search could add nothing (#52).
    assert r.status_code == 400 and not ran


def test_old_text_that_is_no_country_is_named_not_made_a_card():
    user = {"preferred_locations": ["Panvel", "Spain"]}
    assert [c["country"] for c in m.markets_of(user)] == ["Spain"]
    assert m.dropped_from_legacy(user) == ["Panvel"]
