"""One card per country: its cities, sponsorship answer and expected salary."""

import pytest
from pydantic import ValidationError

from services import markets as m


def _card(country, **kw):
    return m.Market(country=country, **kw).model_dump()


def test_amount_without_currency_or_period_is_rejected():
    for bad in (
        {"salary_amount": 40000},
        {"salary_amount": 40000, "salary_currency": "EUR"},
        {"salary_amount": -1, "salary_currency": "EUR", "salary_period": "year"},
    ):
        with pytest.raises(ValidationError):
            m.Market(country="Ireland", **bad)


def test_unknown_sponsorship_becomes_unanswered():
    assert m.Market(country="Ireland", sponsorship="maybe").sponsorship == ""


def test_salary_text():
    card = _card(
        "Ireland", salary_amount=60000, salary_currency="eur", salary_period="year"
    )
    assert m.salary_text(card) == "60000 EUR per year"
    assert m.salary_text(_card("Ireland")) == ""
    assert m.salary_text(None) == ""


LEGACY = {
    "preferred_locations": ["Dublin Ireland", "Bangalore India", "Europe", "Remote"],
    "visa_country": "Ireland",
    "visa_type": "Stamp 1G",
    "can_work_without_sponsorship": "no",
    "min_salary": 40000,
}


def test_legacy_fields_become_cards():
    cards = m.markets_of(LEGACY)
    assert [(c["country"], c["cities"], c["sponsorship"]) for c in cards] == [
        ("Ireland", ["Dublin"], "needed"),
        ("India", ["Bangalore"], ""),
        ("Remote", [], ""),
    ]
    assert "Europe" in m.dropped_from_legacy(LEGACY)  # a region is not a country card
    assert cards[0]["visa_type"] == "Stamp 1G" and cards[1]["visa_type"] == ""
    assert all(c["salary_amount"] is None and c["active"] for c in cards)


def test_legacy_answer_without_visa_country_applies_to_all_cards():
    user = {
        "preferred_locations": ["London UK", "Dubai UAE"],
        "can_work_without_sponsorship": "yes",
    }
    assert [(c["country"], c["sponsorship"]) for c in m.markets_of(user)] == [
        ("United Kingdom", "not_needed"),
        ("United Arab Emirates", "not_needed"),
    ]


def test_saved_empty_list_is_not_replaced_by_legacy():
    assert m.markets_of({**LEGACY, "markets": []}) == []


def test_inactive_card_is_not_searched():
    user = {
        "markets": [
            _card("India", cities=["Pune", "Bangalore"]),
            _card("Germany", cities=["Berlin"], active=False),
            _card("Qatar"),
            _card("Remote"),
        ]
    }
    assert m.search_locations(user) == [
        "Pune, India",
        "Bangalore, India",
        "Qatar",
        "Remote",
    ]


USER = {
    "markets": [_card("India", cities=["Pune"]), _card("Germany", cities=["Berlin"])]
}


def test_job_matches_its_search_location_before_its_text():
    job = {"search_location": "Pune, India", "location": "Berlin, Germany"}
    assert m.market_for_job(USER, job)["country"] == "India"


def test_job_matches_by_location_text():
    assert m.market_for_job(USER, {"location": "Munich"})["country"] == "Germany"
    assert m.market_for_job(USER, {"location": "Pune, MH"})["country"] == "India"


def test_job_in_no_card_returns_none():
    assert m.market_for_job(USER, {"location": "Toronto, Canada"}) is None
    assert m.market_for_job(USER, None) is None
