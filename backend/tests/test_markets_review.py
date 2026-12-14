"""Cases found in review: existing users must not lose behaviour when cards replace old fields."""

import pytest

from routes.cv import _autofill_preferences_from_cv
from services import job_chat
from services import markets as m
from services import work_rights as wr
from services.cv_latex_boilerplate import _work_auth_line
from tests.test_abuse_limits import api  # noqa: F401  (fixture)

DUBLIN = {"location": "Dublin, Ireland"}


def test_visa_answer_survives_when_its_country_has_no_location():
    cards = m.markets_of(
        {
            "preferred_locations": ["Berlin Germany"],
            "visa_country": "Ireland",
            "visa_type": "Stamp 4",
            "can_work_without_sponsorship": "yes",
        }
    )
    ireland = next(c for c in cards if c["country"] == "Ireland")
    assert (ireland["sponsorship"], ireland["visa_type"], ireland["active"]) == (
        "not_needed",
        "Stamp 4",
        False,
    )


def test_cv_upload_keeps_the_visa_answer():
    user = {"visa_country": "Ireland", "can_work_without_sponsorship": "no"}
    cards = _autofill_preferences_from_cv({"location": "Dublin, Ireland"}, user)[
        "markets"
    ]
    assert [
        (c["country"], c["sponsorship"], c["active"], c["cities"]) for c in cards
    ] == [("Ireland", "needed", True, ["Dublin"])]


def test_remote_card_never_carries_or_applies_work_rights():
    user = {
        "preferred_locations": ["Remote", "Dublin Ireland"],
        "can_work_without_sponsorship": "yes",
        "visa_type": "Stamp 4",
    }
    remote = m.markets_of(user)[0]
    assert (remote["sponsorship"], remote["visa_type"]) == ("", "")
    saved = {"markets": [{**remote, "sponsorship": "needed", "visa_type": "Stamp 4"}]}
    job = {"location": "Remote"}
    assert _work_auth_line(saved, job) == ""
    assert "Remote" not in wr.prompt_line(saved, job)


def test_a_remote_search_hit_in_a_card_country_uses_that_card():
    user = {
        "markets": [
            m.Market(country="Remote").model_dump(),
            m.Market(country="Germany", sponsorship="needed").model_dump(),
        ]
    }
    job = {"location": "Berlin, Germany", "search_location": "Remote"}
    assert m.market_for_job(user, job)["country"] == "Germany"
    assert m.market_for_job(user, {"search_location": "Remote"})["country"] == "Remote"


def test_northern_ireland_is_not_ireland():
    cards = m.markets_of({"preferred_locations": ["Belfast, Northern Ireland"]})
    assert cards[0]["country"] == "United Kingdom"
    ireland = {"markets": [m.Market(country="Ireland").model_dump()]}
    assert m.market_for_job(ireland, {"location": "Belfast, Northern Ireland"}) is None
    assert not wr.in_country({"location": "Belfast, Northern Ireland"}, "Ireland")


def test_a_whole_country_entry_keeps_searching_the_whole_country():
    for order in (["Ireland", "Dublin Ireland"], ["Dublin Ireland", "Ireland"]):
        assert m.search_locations({"preferred_locations": order}) == ["Ireland"]


@pytest.mark.anyio
async def test_old_long_notes_can_be_saved_unchanged_but_not_grown(api):  # noqa: F811
    c, db, uid, _ = api
    long = "x" * 6000
    await db.users.update_one({"_id": uid}, {"$set": {"about_me": long}})
    r = await c.patch("/users/preferences", json={"about_me": long})
    assert r.status_code == 200, r.text
    r = await c.patch("/users/preferences", json={"about_me": long + "y"})
    assert r.status_code == 422
    assert (await db.users.find_one({"_id": uid}))["about_me"] == long


def test_tracing_wraps_the_reply_not_the_cv():
    assert not hasattr(job_chat._chat_cv, "__wrapped__")
    assert hasattr(job_chat.reply_to_job_chat, "__wrapped__")
