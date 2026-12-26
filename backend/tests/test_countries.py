"""One country list: spelling, the entry points, and a bad saved country never blocks."""

import re
from pathlib import Path

import pytest

from tests.test_abuse_limits import api  # noqa: F401  (fixture)
from services.countries import ALIASES, COUNTRIES, canonical_country, suggest_country
from services.markets import _from_legacy, dropped_from_legacy
from services.readiness import gaps_new

FRONTEND_LIST = (
    Path(__file__).resolve().parents[2] / "frontend/src/utils/countryList.ts"
)


def test_list_is_clean_and_aliases_point_into_it():
    assert len(set(COUNTRIES)) == len(COUNTRIES) == 200
    assert list(COUNTRIES) == sorted(COUNTRIES)
    assert all(target in COUNTRIES for target in ALIASES.values())


def test_frontend_copy_matches():
    names = re.findall(r'^\s+"([^"]+)",$', FRONTEND_LIST.read_text(), re.M)
    assert names == list(COUNTRIES)


@pytest.mark.parametrize(
    "text,want",
    [
        ("ireland", "Ireland"), ("  IRELAND ", "Ireland"), ("uk", "United Kingdom"),
        ("Saudi Arab", "Saudi Arabia"), ("USA", "United States"), ("Remote", "Remote"),
        ("Panvel", None), ("Mumbai", None), ("", None), ("New  Zealand", "New Zealand"),
    ],
)  # fmt: skip
def test_canonical_country(text, want):
    assert canonical_country(text) == want


def test_suggestions_only_when_unambiguous():
    assert suggest_country("Saudi Ara") == "Saudi Arabia"
    assert suggest_country("Panvel") is None
    assert suggest_country("Ind") is None  # too short
    assert suggest_country("Guine") is None  # Guinea, Guinea-Bissau


def _user(**kw):
    return {"cv": {"x": 1}, "primary_role": "Dev", "nationality": "Irish", **kw}


def _card(country, **kw):
    return {"country": country, "cities": [], "active": True, "sponsorship": "", **kw}


def test_old_location_text_that_is_no_country_makes_no_card():
    user = {"preferred_locations": ["Panvel", "Dublin Ireland"]}
    assert [c["country"] for c in _from_legacy(user)] == ["Ireland"]
    assert "Panvel" in dropped_from_legacy(user)


def test_bad_saved_country_never_blocks_the_rest():
    ok = _card("Ireland", sponsorship="needed")
    user = _user(markets=[_card("Panvel"), ok])
    assert gaps_new(user) == []  # no sponsorship question for Panvel


def test_only_bad_country_says_add_a_country():
    assert "markets" in gaps_new(_user(markets=[_card("Panvel")]))


# the PATCH route and CV autofill
@pytest.mark.anyio
async def test_new_bad_country_is_refused_saved_one_is_kept(api):  # noqa: F811
    c, db, uid, _ = api
    bad = await c.patch("/users/preferences", json={"markets": [_card("Panvel")]})
    assert bad.status_code == 422 and "Pick one from the list" in bad.json()["detail"]

    await db.users.update_one({"_id": uid}, {"$set": {"markets": [_card("Panvel")]}})
    same = await c.patch(
        "/users/preferences", json={"markets": [_card("Panvel"), _card("uk")]}
    )
    assert same.status_code == 200, same.text
    saved = (await db.users.find_one({"_id": uid}))["markets"]
    assert [m["country"] for m in saved] == [
        "Panvel",
        "United Kingdom",
    ]  # alias spelled right
    # a saved bad country does not stop an unrelated save
    role = await c.patch(
        "/users/preferences", json={"markets": saved, "primary_role": "Dev"}
    )
    assert role.status_code == 200


def test_cv_location_that_is_no_country_adds_no_card():
    from routes.cv import _autofill_preferences_from_cv as fill

    assert "markets" not in fill({"location": "Panvel, Maharashtra"}, {"markets": []})
    got = fill({"location": "Dublin, Ireland"}, {"markets": []})
    assert [m["country"] for m in got["markets"]] == ["Ireland"]
