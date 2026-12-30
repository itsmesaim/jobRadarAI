"""Places written in another language match like their English names."""

import pytest
from bson import ObjectId

from routes.jobs import _build_list_query
from services import places
from services.countries import canonical_country
from services.job_dedup import content_fingerprint
from services.markets import home_search, location_ok, market_for_job, split_location
from services.place_names import PLACES
from services.work_rights import in_country


def _user(*cards):
    return {
        "markets": [
            {"country": c, "cities": list(cities), "active": True}
            for c, *cities in cards
        ]
    }


UAE = _user(("United Arab Emirates", "Dubai"))
SAUDI = _user(("Saudi Arabia", "Riyadh"))
KUWAIT = _user(("Kuwait", "Kuwait City"))
QATAR = _user(("Qatar", "Doha"))


@pytest.mark.parametrize(
    "user, where",
    [
        # Arabic only
        (UAE, "دبي"),
        (UAE, "دبي، الإمارات العربية المتحدة"),
        (UAE, "ابو ظبي"),
        (UAE, "أبوظبي"),
        (SAUDI, "الرياض"),
        (SAUDI, "جدة، المملكة العربية السعودية"),
        (SAUDI, "جده"),
        (SAUDI, "مكة المكرمة"),
        (KUWAIT, "الكويت"),
        (KUWAIT, "مدينة الكويت"),
        (KUWAIT, "السالمية"),
        (QATAR, "الدوحة"),
        (QATAR, "لوسيل، قطر"),
        # Arabic and English together
        (UAE, "دبي, United Arab Emirates"),
        (UAE, "Dubai دبي"),
        (UAE, "Business Bay, دبي"),
        (SAUDI, "Riyadh, السعودية"),
        (SAUDI, "الرياض (Hybrid)"),
        (KUWAIT, "Sharq, الكويت"),
        (QATAR, "West Bay - الدوحة"),
        # Vowel marks, stretched letters and invisible direction marks
        (UAE, "دُبَيّ"),
        (UAE, "دبـــي"),
        (UAE, "\u200fدبي\u200e"),
        # Remote, tied to a country the user searches
        (UAE, "Remote - الإمارات"),
    ],
)
def test_a_gulf_place_in_arabic_matches_its_card(user, where):
    assert location_ok(user, where)
    card = market_for_job(user, {"location": where})
    assert card and card["country"] == user["markets"][0]["country"]


@pytest.mark.parametrize(
    "user, where",
    [
        (UAE, "الرياض"),
        (UAE, "الدوحة، قطر"),
        (SAUDI, "دبي, UAE"),
        (KUWAIT, "Remote - قطر"),
        (UAE, "القاهرة، مصر"),
        (QATAR, "قطرة"),  # a longer word that only starts like the name
        # A district of Riyadh with the name of a Qatari city
        (QATAR, "الريان، الرياض"),
    ],
)
def test_a_place_elsewhere_still_does_not_match(user, where):
    assert not location_ok(user, where)


def test_a_card_city_typed_in_arabic_matches_both_spellings():
    user = _user(("United Arab Emirates", "أبوظبي"), ("United Arab Emirates", "دبي"))
    for where in ("دبي", "Dubai"):
        assert market_for_job(user, {"location": where})["cities"] == ["دبي"]


def test_the_job_goes_under_the_right_search_and_work_rights():
    user = _user(("United Arab Emirates", "Dubai"), ("Qatar", "Doha"))
    assert (
        home_search(user, "Dubai, United Arab Emirates", "الدوحة", "") == "Doha, Qatar"
    )
    assert in_country({"location": "دبي"}, "UAE")
    assert not in_country({"location": "دبي"}, "Qatar")


def test_countries_and_old_settings_in_arabic_are_understood():
    assert canonical_country("الإمارات") == "United Arab Emirates"
    assert canonical_country("دبي") is None
    assert split_location("دبي، الإمارات") == ("United Arab Emirates", "Dubai")


def test_two_arabic_cities_are_two_jobs_and_one_city_is_one_job():
    of = lambda where: content_fingerprint("Developer", "Acme", where)
    assert of("دبي") != of("الرياض")
    assert of("دبي، الإمارات") == of("Dubai, United Arab Emirates")


@pytest.mark.anyio
@pytest.mark.parametrize(
    "q, wanted",
    [
        ("Dubai", {"دبي، الإمارات", "Dubai, UAE"}),
        ("dubai", {"دبي، الإمارات", "Dubai, UAE"}),
        ("دبي", {"دبي، الإمارات", "Dubai, UAE"}),
        ("UAE", {"دبي، الإمارات", "Dubai, UAE"}),
        ("Riyadh", {"الرياض"}),
        ("Dub", {"Dubai, UAE"}),
        ("(", set()),
    ],
)
async def test_the_dashboard_search_finds_both_spellings(mongo_db, q, wanted):
    uid = str(ObjectId())
    for where in ("دبي، الإمارات", "Dubai, UAE", "الرياض"):
        await mongo_db.jobs.insert_one(
            {"title": "Developer", "location": where, "crawled_by": uid}
        )
    query = _build_list_query(
        uid, score_min=0, score_max=10, rating="all", status=None, source=None, q=q
    )
    assert {j["location"] async for j in mongo_db.jobs.find(query)} == wanted


@pytest.mark.parametrize("english, country, others", PLACES)
def test_every_name_in_the_list_leads_to_its_place(english, country, others):
    assert not country or canonical_country(country) == country
    for name in others:
        got = places.in_english(name)
        assert got == (f"{english}, {country}" if country else english), name


def test_a_new_language_needs_only_a_new_entry(monkeypatch):
    monkeypatch.setattr(places, "PLACES", [("Munich", "Germany", ["München"])])
    monkeypatch.setattr(places, "_INDEX", places._index())
    places.in_english.cache_clear()
    try:
        assert location_ok(_user(("Germany", "Munich")), "München")
    finally:
        places.in_english.cache_clear()


def test_text_without_a_listed_name_is_untouched():
    for text in ("Dublin, Ireland", "São Paulo", "القاهرة", "", "Remote"):
        assert places.in_english(text) == text
