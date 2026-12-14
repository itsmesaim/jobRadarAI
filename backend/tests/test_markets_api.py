"""Saving and reading country cards, levels, stack switch and the notes tidy-up."""

import pytest

from routes import users as users_routes
from tests.test_abuse_limits import api  # noqa: F401  (fixture)

CARD = {
    "country": "Germany",
    "cities": ["Berlin"],
    "active": False,
    "sponsorship": "needed",
    "salary_amount": 60000,
    "salary_currency": "EUR",
    "salary_period": "year",
}


@pytest.mark.anyio
async def test_markets_round_trip(api):  # noqa: F811
    c, *_ = api
    body = {
        "markets": [CARD],
        "experience_level": "graduate",
        "switching_from": "Java",
        "switching_to": "AI engineering",
    }
    r = await c.patch("/users/preferences", json=body)
    assert r.status_code == 200, r.text
    got = (await c.get("/users/preferences")).json()
    assert got["markets"] == [{**CARD, "visa_type": ""}]
    assert got["experience_level"] == "graduate"
    assert (got["switching_from"], got["switching_to"]) == ("Java", "AI engineering")


@pytest.mark.anyio
async def test_nine_markets_is_refused(api):  # noqa: F811
    c, *_ = api
    cards = [{"country": f"C{i}"} for i in range(9)]
    r = await c.patch("/users/preferences", json={"markets": cards})
    assert r.status_code == 422


@pytest.mark.anyio
async def test_save_without_markets_keeps_saved_cards(api):  # noqa: F811
    c, db, uid, _ = api
    await c.patch(
        "/users/preferences",
        json={"markets": [CARD], "experience_level": "senior", "switching_to": "AI"},
    )
    # an old browser tab: none of the new fields, some old ones
    r = await c.patch(
        "/users/preferences",
        json={"primary_role": "Dev", "preferred_locations": ["Cork"]},
    )
    assert r.status_code == 200
    saved = await db.users.find_one({"_id": uid})
    assert saved["markets"][0]["country"] == "Germany"
    assert saved["experience_level"] == "senior" and saved["switching_to"] == "AI"


@pytest.mark.anyio
async def test_old_fields_stay_in_the_database(api):  # noqa: F811
    c, db, uid, _ = api
    await db.users.update_one({"_id": uid}, {"$set": {"min_salary": 40000}})
    await c.patch("/users/preferences", json={"markets": []})
    assert (await db.users.find_one({"_id": uid}))["min_salary"] == 40000


@pytest.mark.anyio
async def test_unknown_level_is_refused(api):  # noqa: F811
    c, *_ = api
    r = await c.patch("/users/preferences", json={"experience_level": "wizard"})
    assert r.status_code == 422


@pytest.mark.anyio
async def test_save_never_calls_the_model(api):  # noqa: F811
    c, db, uid, cleaned = api
    await c.patch("/users/preferences", json={"about_me": "my own words"})
    assert cleaned == []
    assert (await db.users.find_one({"_id": uid}))["about_me"] == "my own words"


@pytest.mark.anyio
async def test_tidy_returns_cleaned_text_and_saves_nothing(api):  # noqa: F811
    c, db, uid, cleaned = api
    r = await c.post("/users/notes/tidy", json={"text": "me wants ai job"})
    assert r.json() == {"text": "cleaned"} and cleaned == ["me wants ai job"]
    assert "about_me" not in await db.users.find_one({"_id": uid})


@pytest.mark.anyio
async def test_tidy_out_of_credits_is_429(api, monkeypatch):  # noqa: F811
    c, _, _, cleaned = api

    async def no_credits(user):
        return False, "No AI credits left today."

    monkeypatch.setattr(users_routes, "check_ai_token_quota", no_credits)
    r = await c.post("/users/notes/tidy", json={"text": "hello"})
    assert r.status_code == 429 and cleaned == []


def test_cv_location_adds_a_card_only_when_none():
    from routes.cv import _autofill_preferences_from_cv

    cv = {"location": "Pune, India"}
    added = _autofill_preferences_from_cv(cv)["markets"]
    assert [(m["country"], m["cities"]) for m in added] == [("India", ["Pune"])]
    for user in ({"markets": [CARD]}, {"preferred_locations": ["Dublin"]}):
        assert "markets" not in _autofill_preferences_from_cv(cv, user)
