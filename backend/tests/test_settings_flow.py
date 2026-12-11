"""Settings and Profile values must reach the job search and the rating prompt.

Each case sets one field the way the Settings page saves it, rates a job with a
fake LLM, and checks the exact text the model would read. If a field stops
reaching the prompt, ratings silently ignore what the user told us.
"""

import pytest

from services import jobsapi_indeed_crawler as indeed
from services import jooble_crawler as jooble
from services import rating
from tests.test_rating import USER, _job, _rating, llm  # noqa: F401  (fixture)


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
        (
            {"use_salary_in_rating": True, "min_salary": 55000},
            "Minimum salary: 55000 per year",
        ),
    ],
)
async def test_setting_reaches_rating_prompt(llm, fields, expected):  # noqa: F811
    assert expected in await _prompt(llm, **fields)


@pytest.mark.anyio
async def test_salary_ignored_unless_user_opts_in(llm):  # noqa: F811
    prompt = await _prompt(llm, min_salary=55000, use_salary_in_rating=False)
    assert "Minimum salary" not in prompt


@pytest.mark.anyio
async def test_unset_fields_say_not_specified(llm):  # noqa: F811
    prompt = await _prompt(llm)
    assert "Nationality: not specified" in prompt
    assert "Visa/permit status: not specified" in prompt


@pytest.mark.parametrize("crawler", [jooble, indeed])
def test_target_roles_and_skills_drive_search_terms(crawler):
    user = {
        "primary_role": "Marketing Data Analyst",
        "secondary_roles": ["CRM Analyst"],
        "key_skills": ["SQL", "Power BI"],
    }
    terms = crawler._build_search_terms(user)
    assert terms[0] == "Marketing Data Analyst"
    assert "CRM Analyst" in terms
    assert "Marketing Data Analyst SQL" in terms


@pytest.mark.parametrize("crawler", [jooble, indeed])
def test_no_key_skills_falls_back_to_cv_skills(crawler):
    user = {
        "primary_role": "Data Analyst",
        "cv": {
            "structured": {"skills": [{"category": "Tools", "items": ["Excel", "SQL"]}]}
        },
    }
    terms = crawler._build_search_terms(user)
    assert any("Excel" in t or "SQL" in t for t in terms[1:])


@pytest.mark.parametrize("crawler", [jooble, indeed])
def test_no_roles_searches_by_skills(crawler):
    assert crawler._build_search_terms({"key_skills": ["Python", "Go"]})[:2] == [
        "Python",
        "Go",
    ]
