"""The CV header and the job chat use the card of the job's country."""

from services import job_chat
from services import markets as m
from services.cv_latex_boilerplate import _work_auth_line

DUBLIN = {"location": "Dublin, Ireland"}
BERLIN = {"location": "Berlin"}
PUNE = {"location": "Pune, India"}


def _card(country, **kw):
    return m.Market(country=country, **kw).model_dump()


USER = {
    "markets": [
        _card(
            "Ireland",
            sponsorship="not_needed",
            visa_type="Stamp 1G",
            salary_amount=60000,
            salary_currency="EUR",
            salary_period="year",
        ),
        _card("Germany", sponsorship="needed", visa_type="Student"),
        _card("India"),
    ]
}


def test_header_uses_the_jobs_country():
    assert _work_auth_line(USER, DUBLIN) == "Eligible to work in Ireland (Stamp 1G)"


def test_header_empty_when_sponsorship_needed_or_unknown():
    assert _work_auth_line(USER, BERLIN) == ""
    assert _work_auth_line(USER, PUNE) == ""


def test_header_empty_without_a_matching_card():
    assert _work_auth_line(USER, {"location": "Toronto"}) == ""
    assert _work_auth_line(USER) == ""


def test_header_is_unchanged_for_users_without_cards():
    old = {"visa_country": "Ireland", "visa_type": "Stamp 1G"}
    assert _work_auth_line(old, BERLIN) == "Eligible to work in Ireland (Stamp 1G)"


def test_chat_context_has_the_saved_salary():
    assert "EXPECTED_SALARY: 60000 EUR per year" in job_chat._chat_cv(USER, DUBLIN)


def test_chat_context_asks_for_a_blank_when_not_given():
    text = job_chat._chat_cv(USER, PUNE)
    assert "EXPECTED_SALARY: not given" in text
    assert "[your expected salary]" in text and "60000" not in text
