# ruff: noqa: F811  (pytest fixtures imported from other test files)
"""#19 and #20: job posts that offer sponsorship, and the many ways of refusing it."""

import pytest

from services import rating
from services import work_rights as wr
from tests.test_rating import JD, USER, _job, _rating, llm  # noqa: F401

OFFERS = [
    "We don't just offer great pay, we also provide visa sponsorship.",
    "We don\u2019t just offer great pay \u2014 we provide visa sponsorship too.",
    "Do not worry about relocation, we provide visa sponsorship.",
    "Not only do we offer relocation help, we offer visa sponsorship.",
    "If you cannot work in Ireland today, we offer visa sponsorship.",
    "No visa sponsorship is needed for EU citizens; we sponsor everyone else.",
    "No visa? No problem. Visa sponsorship is available.",
    "You will not need to arrange a work permit yourself: we provide sponsorship.",
]
REFUSALS = [
    "This role is not eligible for visa sponsorship.",
    "We are unable to sponsor applicants for this role.",
    "We cannot sponsor at this time.",
    "Visa sponsorship not available",
    "\u2022 Visa sponsorship: not available\n\u2022 Hybrid",
    "Sponsorship is currently not available.",
    "This position does not qualify for sponsorship.",
    "Sponsorship cannot be provided.",
    "Sponsorship will not be provided for this vacancy.",
    "Unfortunately we\u2019re unable to offer visa sponsorship.",
    "Visa Sponsorship - Not Offered",
    "We are unable to sponsor or take over sponsorship of an employment visa.",
    "The company does not sponsor work visas.",
    "Sponsorship: No",
    "We can't provide sponsorship for this position",
    "Applicants requiring sponsorship will not be considered.",
]
NEITHER = [
    "We cannot sponsor every conference you like.",
    "Sponsorship of local meetups is not something we do by halves.",
    "No sponsorship experience needed to join our events team.",
]


def _user(answer="no"):
    return {**USER, "visa_country": "Ireland", "can_work_without_sponsorship": answer}


async def _scored(llm, sentence, answer="no"):
    llm.responses = [_rating(score=9)]
    job = {**_job(), "location": "Dublin, Ireland", "full_text": f"{JD}\n{sentence}"}
    job.pop("jd_chunks")
    return await rating.rate_job_for_user(job, _user(answer))


@pytest.mark.anyio
@pytest.mark.parametrize("sentence", OFFERS)
async def test_a_post_that_offers_sponsorship_is_not_rejected(llm, sentence):
    r = await _scored(llm, sentence)
    assert (r["score"], r["auto_reject"]) == (9, False), r.get("work_rights_note")
    assert not r.get("work_rights_note")


@pytest.mark.anyio
@pytest.mark.parametrize("sentence", REFUSALS)
async def test_a_post_that_refuses_sponsorship_is_rejected(llm, sentence):
    r = await _scored(llm, sentence)
    assert (r["score"], r["auto_reject"]) == (2, True), sentence
    assert r["verdict"].startswith("Needs sponsorship and the posting offers none.")


@pytest.mark.parametrize("sentence", NEITHER)
def test_other_sponsoring_is_not_about_visas(sentence):
    assert wr.says_no_sponsorship(sentence) is None


@pytest.mark.anyio
async def test_a_post_saying_both_is_a_note_for_the_user_to_check(llm):
    text = "No visa sponsorship for interns. We offer visa sponsorship for engineers."
    r = await _scored(llm, text)
    assert (r["score"], r["auto_reject"]) == (9, False)
    assert "also" in r["work_rights_note"] and "Check" in r["work_rights_note"]
