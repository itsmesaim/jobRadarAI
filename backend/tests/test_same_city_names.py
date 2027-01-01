"""R31: a city name shared by two countries. The state or province written beside it decides."""

import pytest

from services.job_dedup import _country_codes
from services.markets import location_ok, market_for_job, split_location
from services.work_rights import in_country


def _user(country, *cities):
    return {"markets": [{"country": country, "cities": list(cities), "active": True}]}


# (written place, the country it is in, a country with a better known place of that name)
SHARED = [
    ("London, Ontario", "Canada", "United Kingdom"),
    ("London, ON", "Canada", "United Kingdom"),
    ("London ON", "Canada", "United Kingdom"),
    ("London, ON N6A 1B7", "Canada", "United Kingdom"),
    ("London, ON, CA", "Canada", "United Kingdom"),
    ("London, Ontario, Canada", "Canada", "United Kingdom"),
    ("London, ON (Hybrid)", "Canada", "United Kingdom"),
    ("Remote - London, ON", "Canada", "United Kingdom"),
    ("London, KY", "United States", "United Kingdom"),
    ("London, Kentucky", "United States", "United Kingdom"),
    ("East London, South Africa", "South Africa", "United Kingdom"),
    ("Cambridge, ON", "Canada", "United Kingdom"),
    ("Cambridge, MA", "United States", "United Kingdom"),
    ("Birmingham, AL", "United States", "United Kingdom"),
    ("Manchester, NH 03101", "United States", "United Kingdom"),
    ("Newcastle, New South Wales", "Australia", "United Kingdom"),
    ("Dublin, OH", "United States", "Ireland"),
    ("Dublin, CA", "United States", "Ireland"),
    ("Waterford, CT", "United States", "Ireland"),
    ("Perth, ON", "Canada", "Australia"),
    ("Sydney, Nova Scotia", "Canada", "Australia"),
    ("Sydney, NS", "Canada", "Australia"),
    ("Melbourne, FL", "United States", "Australia"),
    ("Paris, Ontario", "Canada", "France"),
    ("Paris, TX", "United States", "France"),
    ("Vancouver, WA", "United States", "Canada"),
    ("Ontario, CA", "United States", "Canada"),
    ("New Brunswick, NJ", "United States", "Canada"),
    ("Amsterdam, NY", "United States", "Netherlands"),
    # Two letters that are a US state and also a country or an Australian state.
    ("Perth, WA", "Australia", "United States"),
    ("Toronto, CA", "Canada", "United States"),
    ("Berlin, DE", "Germany", "United States"),
    ("Bangalore, IN", "India", "United States"),
    ("Tel Aviv, IL", "Israel", "United States"),
]


@pytest.mark.parametrize("where,country,other", SHARED)
def test_a_shared_city_name_matches_only_its_own_country(where, country, other):
    assert location_ok(_user(country), where)
    assert not location_ok(_user(other), where)
    job = {"location": where}
    assert market_for_job(_user(country), job)
    assert market_for_job(_user(other), job) is None
    assert in_country(job, country)
    assert not in_country(job, other)


def test_a_card_with_that_city_is_no_exception():
    assert not location_ok(_user("United Kingdom", "London"), "London, ON")
    assert location_ok(_user("Canada", "London"), "London, ON")
    both = {"markets": _user("United Kingdom", "London")["markets"]}
    both["markets"] += _user("Canada")["markets"]
    assert market_for_job(both, {"location": "London, Ontario"})["country"] == "Canada"
    assert market_for_job(both, {"location": "London"})["country"] == "United Kingdom"


def test_the_sources_own_country_picks_the_card():
    for country in ("Canada", "CA"):
        job = {"location": "London", "country": country}
        assert market_for_job(_user("United Kingdom"), job) is None
        assert market_for_job(_user("Canada"), job)


@pytest.mark.parametrize(
    "where",
    [
        "London", "London, UK", "London, United Kingdom", "London, England", "London, GB",
        "Greater London", "London (Hybrid)", "London OR Remote", "London on site",
        "Remote - London", "London / Toronto, ON", "London; New York, NY", "Cambridge",
    ],
)  # fmt: skip
def test_the_uk_still_matches(where):
    assert market_for_job(_user("United Kingdom"), {"location": where})
    if "NY" not in where and "Toronto" not in where:
        assert location_ok(_user("United Kingdom"), where)


def test_a_place_in_two_countries_reaches_both():
    for country in ("United Kingdom", "Canada"):
        assert location_ok(_user(country), "London, UK / London, ON")


@pytest.mark.parametrize("where", ["Amsterdam, NL", "Eindhoven, NL", "Lima, PE"])
def test_a_country_code_is_not_read_as_a_province(where):
    assert not location_ok(_user("Canada"), where)


def test_an_old_saved_place_gets_the_right_card():
    assert split_location("London, Ontario") == ("Canada", "London, Ontario")
    assert split_location("London") == ("United Kingdom", "London")


def test_two_londons_are_not_one_listing():
    assert _country_codes("London, ON") == _country_codes("London, Ontario") == {"ca"}
    assert _country_codes("Newcastle, New South Wales") == {"au"}
    assert _country_codes("London") == {"gb"}
