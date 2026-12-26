"""Job chat routing: which questions reach the AI and which get a free reply.

Every question someone asks about the job must reach the model. Only greetings,
the apply-pack confirm, add-to-CV offers and clear product questions do not.
"""

import pytest

import services.faq_rag as faq_rag
from services.job_chat import route_free_reply

LLM = "llm"

CASES = [
    ("Is this worth applying to?", LLM),
    ("Should I apply?", LLM),
    ("Is this a good fit for me?", LLM),
    ("Why did I get a 7?", LLM),
    ("Why is my score so low?", LLM),
    ("What are my chances?", LLM),
    ("Am I qualified?", LLM),
    ("What's missing from my CV for this?", LLM),
    ("How do I cover the paid social gap in my cover letter?", LLM),
    ("What should I say in the cover letter?", LLM),
    ("Write me a cover letter", "confirm_pack"),
    ("Make a CV and cover letter", "confirm_pack"),
    ("Can you tailor my CV for this?", LLM),
    ("What salary should I ask for?", LLM),
    ("Is the salary good for Dublin?", LLM),
    ("Is this job remote?", LLM),
    ("How many days in the office?", LLM),
    ("Do they sponsor visas?", LLM),
    ("What questions will they ask in the interview?", LLM),
    ("Help me prepare for the interview", LLM),
    ("What should I ask them at the end of the interview?", LLM),
    ("Tell me about this company", LLM),
    ("Is Fakeco a good company to work for?", LLM),
    ("Summarise this job", LLM),
    ("What does this job involve day to day?", LLM),
    ("What tools do they use?", LLM),
    ("Write a follow-up email to the recruiter", LLM),
    ("They haven't replied in a week, what do I do?", LLM),
    ("Why do you want to work here? (form question)", LLM),
    ("Describe a time you used data to change a decision.", LLM),
    ("What is your notice period?", LLM),
    ("I also know Tableau", "propose_master_cv"),
    ("I worked as a freelance analyst at Acme in 2023", "propose_master_cv"),
    ("Make it shorter", LLM),
    ("Translate this to Irish", LLM),
    ("Is this job a scam?", LLM),
    ("Should I apply to this or the CRM one?", LLM),
    ("What's the weather in Dublin?", LLM),  # the model declines, not a regex
    ("How does JobRadar work?", "faq"),
    ("How does Candour work?", "faq"),
    ("hi", "local_match"),
    # Words the Help FAQ treats as product terms, asked about the job
    ("Is this role too senior for me?", LLM),
    ("Do I need a cover letter for this?", LLM),
    ("I'm not sure, should I still apply?", LLM),
    ("thanks, now how do I cover the gap?", LLM),
]


@pytest.fixture(autouse=True)
def fake_faq(monkeypatch):
    monkeypatch.setattr(faq_rag, "answer_from_faq", lambda m: {"source": "faq"})


def _route(msg):
    r = route_free_reply(msg, has_prior_reply=True)
    if r is None:
        return LLM
    return r.get("action") or r.get("source")


@pytest.mark.parametrize("msg,expected", CASES)
def test_route(msg, expected):
    assert _route(msg) == expected


def test_tableau_offer_names_the_skill():
    r = route_free_reply("I also know Tableau", has_prior_reply=True)
    assert r["proposal"]["kind"] == "skill" and r["proposal"]["items"] == ["Tableau"]


def test_pack_is_never_started_from_chat():
    r = route_free_reply("Write me a cover letter")
    assert r["action"] == "confirm_pack" and "AI credits" in r["reply"]


# "I know ..." about the job or the recruiter is a question for the model, not a CV edit.
import pytest as _pytest  # noqa: E402

from services import job_chat as _jc  # noqa: E402


@_pytest.mark.parametrize(
    "msg",
    [
        "i know they use Python, is that a plus for me",
        "I know the hiring manager, how do i mention that",
        "i know the recruiter, should i message them",
        "i also have a job offer elsewhere, how do i compare the two",
        "i know python well, is this a good fit for me",
    ],
)
def test_i_know_questions_are_not_cv_edits(msg):
    assert not _jc._looks_add_to_cv(msg)


@_pytest.mark.parametrize(
    "msg",
    [
        "i also know Docker",
        "i know Go and Rust",
        "i'm skilled in Figma",
        "i also have a project called Weatherly",
        "i also worked as a data analyst at Initech",
        "add GraphQL as a skill",
        "put this on my cv",
        "add my role Support Engineer at Globex",
    ],
)
def test_real_cv_additions_still_route(msg):
    assert _jc._looks_add_to_cv(msg)


def test_jd_wording_is_plain():
    assert (
        _jc.plain_cv_words("The JD lists Kubernetes.")
        == "The job description lists Kubernetes."
    )
    assert (
        _jc.plain_cv_words("JDs vary, tie it to JD themes")
        == "job descriptions vary, tie it to job description themes"
    )
