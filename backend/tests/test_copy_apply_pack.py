"""The Copy apply pack text asks another AI for the same CV and letter the app writes."""

import re
from datetime import date

import pytest

from services import apply_pack as ap
from services import rating, user_time
from services.cover_letter import LENGTH_RULE
from services.markets import spelling_rule
from tests.test_cv_and_job_details import ME
from tests.test_rating import _job

pytestmark = pytest.mark.anyio

NOTES = {
    "Docker": "personal projects only",
    "Terraform": "want to learn",
    "Kafka": "never used it",
}


def _flat(text: str) -> str:
    return " ".join(text.split())


async def _brief(job=None, user=None, **rated) -> str:
    return await rating.generate_job_brief(
        {**_job(), **(job or {})}, {**ME, **(user or {})}, {"score": 7, **rated}
    )


def _instructions(brief: str) -> str:
    return brief.split("JOB BRIEF\n")[0]


async def test_it_uses_the_rules_of_the_in_app_pack():
    asked = _instructions(await _brief())
    for rule in (
        ap.FACT_RULES,
        ap.EXPERIENCE_RULE,
        ap.TAILORING_RULE,
        ap.TENSE_RULE,
        ap.MISSING_TOOL_RULE,
        ap.SKILL_LIMIT_RULE,
        ap.LETTER_GAP_RULE,
        ap.PROJECT_COUNT_RULE,
        ap.PROJECT_TIER_RULE,
    ):
        assert rule in asked and rule in ap.DRAFT_SYSTEM_PROMPT, rule
    assert LENGTH_RULE in asked


async def test_the_cv_is_two_pages_at_most_and_has_no_bullet_count_to_hit():
    asked = _flat(_instructions(await _brief()))
    assert "2 pages at most" in asked
    assert "Never drop a real experience line to reach a bullet count" in asked
    assert "4-6" not in asked and "XYZ" not in asked


async def test_the_instructions_name_no_field_of_the_app():
    asked = _instructions(await _brief())
    assert not re.findall(r"\b[a-z]+_[a-z_]+\b", asked)


async def test_gaps_are_listed_as_things_never_to_claim_or_mention():
    brief = await _brief(gaps=["[Essential] Kubernetes"])
    assert "GAPS TO ADDRESS" not in brief
    head = next(x for x in brief.splitlines() if x.startswith("GAPS"))
    assert "never claim" in head and "never mention" in head
    assert "Kubernetes" in brief.split(head)[1].split("VERDICT:")[0]


async def test_a_skill_they_lack_or_only_want_is_not_among_their_skill_notes():
    brief = await _brief(user={"skill_overrides": NOTES})
    notes, never = brief.split("SKILL NOTES")[-1].split("NEVER CLAIM")
    never = never.split("CONSTRAINTS:")[0]
    assert "Docker: personal projects only" in notes and "Docker" not in never
    for skill in ("Terraform", "Kafka"):
        assert skill in never and skill not in notes
    asked = _flat(_instructions(brief))
    assert "limit" in asked.split("SKILL NOTES")[1]


async def test_no_skill_notes_gives_empty_lists():
    brief = await _brief(user={"skill_overrides": None})
    assert "SKILL NOTES" in brief and "NEVER CLAIM" in brief


@pytest.mark.parametrize(
    "location, want",
    [("Austin, TX", "US spelling"), ("Cork, Ireland", "British spelling")],
)
async def test_spelling_follows_the_jobs_country(location, want):
    job = {"location": location, "country": ""}
    asked = _instructions(await _brief(job))
    assert want in asked and spelling_rule(job) in asked


async def test_the_letter_offers_work_to_this_company_only():
    asked = _flat(_instructions(await _brief()))
    assert "never to a past employer or any other company" in asked


async def test_it_says_what_day_it_is_for_the_user(monkeypatch):
    monkeypatch.setattr(user_time, "user_today", lambda user: date(2027, 3, 9))
    assert "Today is 2027-03-09." in _instructions(await _brief())


async def test_it_calls_no_model(monkeypatch):
    async def no(*a, **k):
        raise AssertionError("the copied text must not use a model")

    for name in ("pick_llm", "env_llm"):
        monkeypatch.setattr(rating, name, no)
    assert await _brief()
