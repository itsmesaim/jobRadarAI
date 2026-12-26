"""Settings and Profile values must reach the job search and the rating prompt.

Each case sets one field the way the Settings page saves it, rates a job with a
fake LLM, and checks the exact text the model would read. If a field stops
reaching the prompt, ratings silently ignore what the user told us.
"""

import pytest

from services import job_match
from services import jooble_crawler as jooble
from services import rating
from tests.test_rating import USER, _job, _rating, llm  # noqa: F401  (fixture)


def _terms(module, user):
    """Search terms from a module: job_match (JSearch) or the Jooble crawler."""
    fn = getattr(module, "build_search_terms", None) or module._build_search_terms
    return fn(user)


async def _prompt(llm, **fields):  # noqa: F811
    llm.responses = [_rating()]
    await rating.rate_job_for_user(_job(), {**USER, **fields})
    return llm.prompt_text()


@pytest.mark.anyio
@pytest.mark.parametrize(
    "fields,expected",
    [
        ({"experience_level": "junior"}, "Stated experience level: junior"),
        ({"nationality": "Irish"}, "Nationality: Irish"),
        ({"visa_status": "Stamp 4"}, "Visa/permit status: Stamp 4"),
        ({"work_authorization": "EU citizen"}, "Work authorization: EU citizen"),
        (
            {"work_mode": {"remote": True, "hybrid": False, "onsite": False}},
            "Acceptable work modes: remote",
        ),
        (
            {"avoid_industries": ["Gambling", "Tobacco"]},
            "Industries to avoid: Gambling, Tobacco",
        ),
        (
            {"skill_overrides": {"Tableau": "Two years of weekly sales dashboards"}},
            "Tableau: Two years of weekly sales dashboards",
        ),
        (
            {"about_me": "I want analytics roles, not sales."},
            "I want analytics roles, not sales.",
        ),
        ({"showcase_projects": ["Churn model for Acme"]}, "1. Churn model for Acme"),
        (
            {"calibration_notes": "Rate fintech roles lower."},
            "Rate fintech roles lower.",
        ),
        ({"switching_to": "AI engineering"}, "to AI engineering"),
    ],
)
async def test_setting_reaches_rating_prompt(llm, fields, expected):  # noqa: F811
    assert expected in await _prompt(llm, **fields)


@pytest.mark.anyio
async def test_a_saved_salary_without_a_currency_is_never_sent(llm):  # noqa: F811
    prompt = await _prompt(llm, min_salary=55000, use_salary_in_rating=True)
    assert "55000" not in prompt


@pytest.mark.anyio
async def test_unset_fields_say_not_specified(llm):  # noqa: F811
    prompt = await _prompt(llm)
    assert "Nationality: not specified" in prompt
    assert "Visa/permit status: not specified" in prompt


@pytest.mark.parametrize("crawler", [jooble, job_match])
def test_target_roles_and_skills_drive_search_terms(crawler):
    user = {
        "primary_role": "Marketing Data Analyst",
        "secondary_roles": ["CRM Analyst"],
        "key_skills": ["SQL", "Power BI"],
    }
    terms = _terms(crawler, user)
    assert terms[0] == "Marketing Data Analyst"
    assert "CRM Analyst" in terms
    assert "Marketing Data Analyst SQL" in terms


@pytest.mark.parametrize("crawler", [jooble, job_match])
def test_no_key_skills_falls_back_to_cv_skills(crawler):
    user = {
        "primary_role": "Data Analyst",
        "cv": {
            "structured": {"skills": [{"category": "Tools", "items": ["Excel", "SQL"]}]}
        },
    }
    terms = _terms(crawler, user)
    assert any("Excel" in t or "SQL" in t for t in terms[1:])


@pytest.mark.parametrize("crawler", [jooble, job_match])
def test_no_roles_searches_by_skills(crawler):
    assert _terms(crawler, {"key_skills": ["Python", "Go"]})[:2] == [
        "Python",
        "Go",
    ]
