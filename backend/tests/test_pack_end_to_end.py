"""P2 and P5: build a letter with a fake model that gives one bad answer at a time, and check
the pack the user actually receives."""

import re
from types import SimpleNamespace

import pytest
from bson import ObjectId

from services import apply_pack as ap
from services import claim_check as cc
from services.pack_fix import letter_faults
from services.pack_quality import check_pack
from tests.redteam_fake import Fake

CV = {
    "name": "Riley Tester",
    "summary": "Python developer.",
    "skills": [
        {"category": "Backend", "items": ["Python", "FastAPI", "Docker", "pytest"]}
    ],
    "experience": [
        {
            "title": "Junior Engineer",
            "company": "Acme",
            "start": "2021",
            "end": "Present",
            "bullets": [
                "Built REST APIs in Python and FastAPI for the billing team.",
                "Wrote pytest tests for the payment service.",
                "Containerised services with Docker.",
            ],
        }
    ],
}
JD = (
    "Backend Developer. Required: Python, FastAPI, Docker. You will build billing APIs "
    "that customers pay through, test the payment service and keep services running. "
) * 4
JOB = {
    "_id": "j1",
    "title": "Backend Developer",
    "company": "Globex",
    "location": "Cork",
    "full_text": JD,
}

# Clean, supported, and short enough (under 180 words) that it is written again.
THIN = {
    "strongest_match": "I built REST APIs in Python and FastAPI for the billing team at Acme.",
    "concrete_example": (
        "I wrote pytest tests for the payment service at Acme. I containerised services "
        "with Docker so each one starts the same way on any laptop. My daily work is "
        "Python, and FastAPI is the framework I know from building those billing APIs. "
        "I like writing the tests before a change goes out to the billing team."
    ),
    "why_this_job": "Your posting describes billing APIs that customers pay through.",
    "close": "I would be glad to talk about how the payment service is tested.",
    "gaps_named": [],
}


def _previous(**letter):
    return {
        "ats_alignment_pct": 80,
        "ats_keywords_matched": ["Python", "FastAPI", "Docker"],
        "ats_keywords_missing": [],
        "tailored_summary": "Python developer.",
        "tailored_experience": [
            {
                "company": "Acme",
                "bullets": [
                    {"text": b, "has_real_metric": False}
                    for b in CV["experience"][0]["bullets"]
                ],
            }
        ],
        "cover_letter": {**THIN, **letter},
        "selected_skills": [{"category": "Backend", "items": CV["skills"][0]["items"]}],
    }


def _sources(human):
    """CV facts for sentences about the candidate, posting lines only for those about the job."""
    return cc.Attribution(
        claims=[
            cc.ClaimSources(
                claim_id=c,
                source_ids=(
                    ["J1", "J2"]
                    if text.startswith("Your ")
                    else ["E1", "K1"]  # no bullet cited, so none counts as a repeat
                ),
            )
            for c, text in re.findall(r"^(\w\d+) \(\w+\): (.*)$", human, re.M)
        ]
    )


def _all_fine(human, skip=()):
    claims = re.findall(r"^CLAIM (\w+): (.*)$", human, re.M)
    return cc.Verdicts(
        claims=[
            cc.Verdict(claim_id=c, problems=[])
            for c, text in claims
            if not any(s in text for s in skip)
        ]
    )


@pytest.fixture
def build(mongo_db, monkeypatch):
    """(letter in the current pack, what the fake model answers) -> what the user gets."""

    async def run(letter=None, rewrite=None, verdicts=_all_fine):
        def reply(schema, system, human):
            if schema is ap.CoverLetterParts:
                return ap.CoverLetterParts(**{**THIN, **(letter or {})})
            if schema is cc.Attribution:
                return _sources(human)
            if schema is cc.Verdicts:
                return verdicts(human)
            if schema is cc.Rewrites:
                return cc.Rewrites(claims=[])
            if schema is cc.LetterRewrite and rewrite:
                return cc.LetterRewrite(**rewrite)
            return None

        monkeypatch.setattr(Fake, "reply", staticmethod(reply))

        async def pick(*a, **k):
            return SimpleNamespace(llm=Fake(), provider="openai", model="fake")

        monkeypatch.setattr(ap, "pick_llm", pick)
        user = {"_id": ObjectId(), "cv": {"structured": CV}}
        events = [
            e
            async for e in ap.generate_apply_pack_stream(
                JOB,
                user,
                {"score": 8, "gaps": []},
                part="cover",
                previous=_previous(**(letter or {})),
            )
        ]
        return dict(events)["done"]

    return run


def _letter_text(done):
    cl = done["content"]["cover_letter"]
    return " ".join(cl[f] for f in cc.LETTER_FIELDS)


def _gate(done):
    """The app's own quality gate, run on the letter that ships."""
    content = ap.ApplyPackContent(**done["content"])
    fails = check_pack(
        content,
        master_text=ap._format_master_cv({"cv": {"structured": CV}}, JOB),
        structured=CV,
        jd_text=JD,
        company=JOB["company"],
        title=JOB["title"],
    )
    return [f for f in letter_faults(fails) if not f.startswith("letter length")]


# ── P2: the last rewrite ──────────────────────────────────────────────────────

_PAD = [
    "Billing work taught me to read an error before touching the code.",
    "Payment tests gave the team a way to see a fault early.",
    "Docker images made local setup the same for everyone.",
    "FastAPI routes stayed small and easy to read.",
    "Python is where I spend most of my working day.",
    "REST endpoints were documented next to the handlers.",
    "A pytest file sits beside the module it covers.",
    "Service containers restart cleanly after a change.",
    "Customer payments go through code that has tests.",
    "Backend problems are the ones I enjoy most.",
    "Small pull requests are how I prefer to work.",
    "Readable logs help the billing team answer questions.",
]
BAD_REWRITE = {
    "strongest_match": "I am excited to apply, as a passionate team player who built REST APIs in Python and FastAPI.",
    "concrete_example": "I have not used Kafka yet. My MASTER CV shows Docker work. "
    + " ".join(["I containerised services with Docker."] * 6),
    "why_this_job": " ".join(_PAD[:6]),
    "close": " ".join(_PAD[6:]),
}


@pytest.mark.anyio
async def test_a_bad_last_rewrite_does_not_replace_a_clean_letter(build):
    done = await build(rewrite=BAD_REWRITE)
    text = _letter_text(done).lower()
    for bad in ("excited to apply", "team player", "kafka", "master cv"):
        assert bad not in text, bad
    assert _gate(done) == []


@pytest.mark.anyio
async def test_a_good_last_rewrite_is_still_used(build):
    good = {
        "strongest_match": THIN["strongest_match"],
        "concrete_example": " ".join(_PAD[:6]),
        "why_this_job": " ".join(_PAD[6:]),
        "close": THIN["close"],
    }
    done = await build(rewrite=good)
    assert "Readable logs" in _letter_text(done)


@pytest.mark.anyio
async def test_the_rewrite_prompt_bans_what_the_gate_rejects(build, monkeypatch):
    from tests.redteam_fake import PROMPTS

    PROMPTS.clear()
    await build()
    system = next(s for s, _ in PROMPTS if s.startswith("Write the cover letter again"))
    for rule in ("never mention a gap", "stock phrases", "dashes"):
        assert rule in system.lower()


@pytest.mark.anyio
async def test_a_fault_left_in_the_sent_letter_is_reported(build):
    # The draft itself carries a stock phrase, and no retry gives a better one.
    done = await build(
        letter={"close": "I look forward to talking about the payment service."}
    )
    assert "look forward to" in _letter_text(done).lower()
    assert any("look forward to" in w for w in done["ats"]["warnings"])
    assert any("look forward to" in n for n in done["content"]["honest_notes"])


# ── P5: a claim the checker skips or fails on ─────────────────────────────────

ALONE = "I designed the billing platform alone."
TITLE = "Senior Test Architect"


def _down(human):
    raise TimeoutError("checker timed out")


@pytest.mark.anyio
async def test_a_skipped_claim_is_asked_again_and_the_user_is_told(build):
    asked = []

    def silent(human):
        asked.append(ALONE in human)
        return _all_fine(human, skip=[ALONE])

    done = await build(letter={"close": ALONE}, verdicts=silent)
    assert asked.count(True) >= 2
    told = " ".join(done["ats"]["warnings"])
    assert ALONE in told and "not fact-checked" in told
    assert any(ALONE in n for n in done["content"]["honest_notes"])


@pytest.mark.anyio
async def test_a_claim_judged_on_the_second_ask_is_acted_on(build):
    calls = []

    def second_time(human):
        calls.append(1)
        if len(calls) == 1:
            return _all_fine(human, skip=[ALONE])
        return cc.Verdicts(
            claims=[
                cc.Verdict(claim_id=c, problems=["no source says alone"])
                for c in re.findall(r"^CLAIM (\w+):", human, re.M)
            ]
        )

    done = await build(letter={"close": ALONE}, verdicts=second_time)
    assert ALONE not in _letter_text(done)


@pytest.mark.anyio
async def test_a_checker_that_fails_warns_the_user(build):
    done = await build(letter={"close": ALONE}, verdicts=_down)
    warning = "We could not fact-check this pack. Read it before you send it."
    assert warning in done["ats"]["warnings"]
    assert warning in done["content"]["honest_notes"]


@pytest.mark.anyio
async def test_nothing_is_warned_when_every_claim_was_checked(build):
    done = await build()
    assert done["ats"]["warnings"] == []


@pytest.mark.anyio
@pytest.mark.parametrize(
    "verdicts", [_down, lambda h: _all_fine(h, skip=[TITLE]), _all_fine]
)
async def test_a_job_title_the_cv_does_not_list_never_ships(build, verdicts):
    done = await build(
        letter={
            "strongest_match": f"As the {TITLE} at Acme, I built REST APIs in Python."
        },
        verdicts=verdicts,
    )
    assert TITLE.lower() not in _letter_text(done).lower()
    assert TITLE.lower() not in done["content"]["tailored_summary"].lower()


@pytest.mark.parametrize(
    "text",
    [
        "As a Junior Engineer at Acme, I built REST APIs.",
        "In my role as an engineer I built REST APIs.",
        "I worked as a developer on the billing APIs.",
        "I would be glad to join as your Backend Developer.",
        "As a result of that work the payment service has tests.",
        "As the team grew, I built REST APIs.",
    ],
)
def test_the_title_rule_leaves_true_sentences_alone(text):
    facts = cc.fact_sheet({"cv": {"structured": CV}}, JOB)
    problems = cc.code_problems(text, "letter", ["E1", "E1.1", "J1"], facts)
    assert not [p for p in problems if "job title" in p], problems


@pytest.mark.parametrize(
    "text",
    [
        "As the Senior Test Architect at Acme, I built REST APIs.",
        "I was a senior engineer on the billing team.",
        "In my role as Engineering Manager I built REST APIs.",
        "I served as the tech lead for the payment service.",
    ],
)
def test_the_title_rule_catches_titles_the_cv_does_not_list(text):
    facts = cc.fact_sheet({"cv": {"structured": CV}}, JOB)
    problems = cc.code_problems(text, "letter", ["E1", "E1.1", "J1"], facts)
    assert [p for p in problems if "job title" in p], problems


@pytest.mark.anyio
async def test_the_result_carries_the_bullet_review(build):
    done = await build()
    checked = done["ats"]["bullet_review"]["bullets"]
    assert [b["text"] for b in checked] == CV["experience"][0]["bullets"]
