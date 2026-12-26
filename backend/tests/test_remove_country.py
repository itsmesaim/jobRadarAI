"""Removing a country saves the whole preferences object the server just sent. Old saved values
must never make the server refuse it."""

import pytest

from tests.test_abuse_limits import api  # noqa: F401  (fixture)


def _card(country, **over):
    return {
        "country": country, "cities": [], "active": True, "sponsorship": "not_needed",
        "visa_type": "", "salary_amount": None, "salary_currency": "", "salary_period": "",
        **over,
    }  # fmt: skip


OLD_VALUES = [
    {"experience_level": "entry"},  # level names we no longer use
    {"experience_level": "lead"},
    {"experience_level": ""},
    {"experience_level": None},
    {"primary_role": None},
    {"secondary_roles": None},
    {"key_skills": None},
    {"nationality": None},
    {"visa_status": None},
    {"timezone": None},
    {"about_me": None},
    {"job_tag_days": 0},
    {"job_tag_days": 999},
    {"job_old_days": 400},
    {"followup_days": "7"},
    {"job_tag_days": 30, "job_old_days": 20},  # tag not smaller than old
    {"job_tag_days": 60},  # alone: above the default old
    {"work_mode": None},
    {"avoid_industries": None},
    {"cv_template_preset": None},
    {"rating_provider": "gone", "rating_model": "gone"},  # model left the catalog
    {"about_me": "x" * 6000},  # saved before the 5000 cap
]


@pytest.mark.anyio
@pytest.mark.parametrize("old", OLD_VALUES, ids=lambda o: str(o)[:50])
async def test_removing_a_country_works_with_old_saved_values(api, old):  # noqa: F811
    c, db, uid, _ = api
    cards = [_card("Panvel"), _card("Ireland"), _card("Spain")]
    await db.users.update_one({"_id": uid}, {"$set": {"markets": cards, **old}})

    # what the page does: read everything, drop one card, send everything back
    got = (await c.get("/users/preferences")).json()
    got["markets"] = [m for m in got["markets"] if m["country"] != "Panvel"]
    res = await c.patch("/users/preferences", json=got)
    assert res.status_code == 200, (old, res.status_code, res.text)
    saved = (await db.users.find_one({"_id": uid}))["markets"]
    assert [m["country"] for m in saved] == ["Ireland", "Spain"]
    again = await c.patch(
        "/users/preferences", json={**got, "markets": [_card("Ireland")]}
    )
    assert again.status_code == 200  # a normal country goes too


@pytest.mark.anyio
@pytest.mark.parametrize(
    "saved,sent",
    [
        ("entry", "junior"), ("lead", "senior"), (" Entry ", "junior"), ("LEAD", "senior"),
        ("senior", "senior"), ("intern", "intern"), ("", "mid"), (None, "mid"),
        ("principal", "mid"), (7, "mid"),
    ],
)  # fmt: skip
async def test_old_experience_levels_map_over_and_only_unknown_ones_become_mid(
    api,
    saved,
    sent,  # noqa: F811
):
    c, db, uid, _ = api
    await db.users.update_one({"_id": uid}, {"$set": {"experience_level": saved}})
    got = (await c.get("/users/preferences")).json()
    assert got["experience_level"] == sent
    assert (await c.patch("/users/preferences", json=got)).status_code == 200
