"""Rating uses the card of the job's own country: salary, sponsorship, stack switch."""

import pytest

from services import markets as m
from services import rating
from services import work_rights as wr
from services.apply_pack import _cv_context, _format_master_cv
from tests.test_rating import JD, USER, _job, _rating, llm  # noqa: F401  (fixture)

NO_SPONSOR = JD + " Please note we are unable to offer visa sponsorship for this role."
DUBLIN = {"location": "Dublin, Ireland"}
PUNE = {"location": "Pune, India"}
TORONTO = {"location": "Toronto, Canada"}


def _user(sponsorship="", **extra):
    ireland = m.Market(
        country="Ireland",
        sponsorship=sponsorship,
        salary_amount=60000,
        salary_currency="EUR",
        salary_period="year",
    )
    india = m.Market(country="India", sponsorship="not_needed")
    return {
        **USER,
        "use_salary_in_rating": True,
        "markets": [ireland.model_dump(), india.model_dump()],
        **extra,
    }


def test_salary_of_the_jobs_country_only():
    text = rating._build_constraints_block(_user(), DUBLIN)
    assert "Expected salary for this country: 60000 EUR per year." in text


@pytest.mark.parametrize("job", [PUNE, TORONTO, None])
def test_no_card_or_no_salary_says_nothing_about_salary(job):
    text = rating._build_constraints_block(_user(min_salary=40000), job)
    assert "salary" not in text.lower()


def test_salary_stays_out_when_the_option_is_off():
    text = rating._build_constraints_block(_user(use_salary_in_rating=False), DUBLIN)
    assert "60000" not in text


def test_switch_line_present_only_when_set():
    assert "switching" not in rating._build_constraints_block(_user(), DUBLIN)
    text = rating._build_constraints_block(
        _user(switching_from="Java", switching_to="AI"), DUBLIN
    )
    assert "switching from Java to AI. This is their goal, not experience" in text


def test_cv_writer_gets_the_jobs_country_too():
    for build in (_format_master_cv, _cv_context):
        assert "60000 EUR" in build(_user(), DUBLIN)
        assert "60000" not in build(_user(), PUNE)


async def _rate(llm, user, location):  # noqa: F811
    llm.responses = [_rating(score=8)]
    return await rating.rate_job_for_user(
        {**_job(), "full_text": NO_SPONSOR, **location}, user
    )


@pytest.mark.anyio
async def test_needed_and_posting_says_none_rejects(llm):  # noqa: F811
    r = await _rate(llm, _user("needed"), DUBLIN)
    assert r["auto_reject"] is True and r["score"] <= 2


@pytest.mark.anyio
async def test_no_answer_notes_but_never_rejects(llm):  # noqa: F811
    r = await _rate(llm, _user(""), DUBLIN)
    assert not r["auto_reject"] and "you have not told us" in r["work_rights_note"]


@pytest.mark.anyio
async def test_unmatched_job_never_rejects(llm):  # noqa: F811
    r = await _rate(llm, _user("needed"), TORONTO)
    assert not r["auto_reject"] and r["work_rights_note"]


@pytest.mark.anyio
async def test_not_needed_adds_no_note(llm):  # noqa: F811
    r = await _rate(llm, _user("needed"), PUNE)
    assert not r["auto_reject"] and not r.get("work_rights_note")


def test_prompt_line_names_the_jobs_country():
    assert wr.prompt_line(_user("needed"), DUBLIN) == (
        "Can work in Ireland without sponsorship: No"
    )
    assert wr.prompt_line(_user(), TORONTO) == (
        "Can work in the target country without sponsorship: not answered"
    )
