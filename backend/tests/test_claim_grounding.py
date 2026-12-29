"""No claim the input does not support, and no listed skill the job asks for lost.

The fixture is the made-up case that failed on 14 December 2026."""

import json
from pathlib import Path

import re

import pytest

import services.apply_pack as ap
from services import claim_check as cc
from services import jd_keywords
from tests.conftest import FakeStructuredLLM

CASE = json.loads((Path(__file__).parent / "fixtures" / "alex_sample.json").read_text())
CV, JOB = CASE["cv"], CASE["job"]
USER = {"cv": {"structured": CV}, "about_me": CASE["about_me"]}
FACTS = cc.fact_sheet(USER, JOB)


@pytest.mark.parametrize(
    "kind,text,ids",
    [
        ("bullet", "End-to-end owner of DocSearch.", ["P1.1"]),
        ("bullet", "End-to-end owner of Ledger.", ["P2.1"]),
        (
            "bullet",
            "Built FastAPI services handling 2 million requests a day, including the REST API surface.",
            ["E1.1"],
        ),
        (
            "bullet",
            "Added pytest coverage and GitHub Actions CI for five repositories, so changes get tested before merge.",
            ["E1.4"],
        ),
        (
            "bullet",
            "Built React dashboards for the support team, so they could see the data they work with directly.",
            ["E2.1"],
        ),
        (
            "bullet",
            "Added an evaluation set of 100 questions to measure retrieval quality instead of judging results by eye.",
            ["P1.2"],
        ),
        (
            "bullet",
            "Built ingestion and retrieval with LangChain and FAISS, from source documents through to searchable vectors.",
            ["P1.1"],
        ),
        (
            "letter",
            "I've spent four years building Python services in FastAPI.",
            ["S", "E1.1"],
        ),
        (
            "letter",
            "I have mentored juniors and reviewed code with product managers.",
            ["J1", "A"],
        ),
        (
            "bullet",
            "Moved batch jobs to async workers, cutting run time from 3 hours to 4 minutes.",
            ["E1.2"],
        ),
    ],
)
def test_unsupported_claims_are_rejected(kind, text, ids):
    assert cc.code_problems(text, kind, ids, FACTS)


@pytest.mark.parametrize(
    "kind,text,ids",
    [
        (
            "bullet",
            "Cut batch run time from 3 hours to 40 minutes by moving jobs to async workers.",
            ["E1.2"],
        ),
        (
            "bullet",
            "Reduced batch run time from 3 hours to 40 minutes using async workers.",
            ["E1.2"],
        ),
        (
            "bullet",
            "Set up pytest coverage and GitHub Actions CI across 5 repositories.",
            ["E1.4"],
        ),
        (
            "summary",
            "Backend engineer, four years building APIs and data pipelines in Python.",
            ["S"],
        ),
        (
            "summary",
            "Before that, at Contoso, I containerised services with Docker.",
            ["E2.3"],
        ),
        (
            "letter",
            "At Northwind Labs I own the MongoDB schema for the billing service.",
            ["E1.3"],
        ),
        ("letter", "I want to move towards AI features.", ["A"]),
        ("letter", "The role asks someone to own APIs end to end.", ["J4"]),
    ],
)
def test_valid_rewording_is_kept(kind, text, ids):
    facts = cc.fact_sheet(USER, {**JOB, "full_text": "Own APIs end to end."})
    assert cc.code_problems(text, kind, ids, facts) == []


def test_missing_or_unknown_or_foreign_ids_are_rejected():
    ok = "Built React dashboards for the support team."
    assert cc.code_problems(ok, "bullet", [], FACTS)
    assert cc.code_problems(ok, "bullet", ["E9.9"], FACTS)
    assert cc.code_problems(ok, "bullet", ["J1"], FACTS)


def _content(bullets, summary, letter):
    return ap.ApplyPackContent(
        ats_alignment_pct=0,
        ats_keywords_matched=[],
        ats_keywords_missing=[],
        tailored_summary=summary,
        tailored_experience=[
            ap.TailoredRole(
                company="Contoso",
                bullets=[
                    ap.TailoredBullet(text=b, has_real_metric=False) for b in bullets
                ],
            )
        ],
        cover_letter=ap.CoverLetterParts(
            strongest_match=letter,
            concrete_example="",
            gaps_named=["Gap: x. Prep: y."],
            close="",
        ),
    )


BAD = (
    "Built React dashboards for the support team, so they could see the data directly."
)


def _ask(llm):
    async def ask(schema, system, human, step):
        out = (await llm.ainvoke([system, human]))["parsed"]
        if out == cc.Verdicts(claims=[]):  # here: "every claim is supported"
            out = cc.Verdicts(
                claims=[
                    cc.Verdict(claim_id=i, problems=[])
                    for i in re.findall(r"^CLAIM (\w+):", human, re.M)
                ]
            )
        return out if isinstance(out, schema) else None

    return ask


@pytest.mark.anyio
async def test_one_rewrite_then_original_text_or_dropped():
    content = _content(
        [BAD],
        "I containerised services with Docker. I mentored juniors.",
        "I led the team.",
    )
    llm = FakeStructuredLLM(
        [
            cc.Attribution(
                claims=[
                    cc.ClaimSources(claim_id=i, source_ids=s)
                    for i, s in [
                        ("b0", ["E2.1"]),
                        ("s0", ["E2.3"]),
                        ("s1", ["A"]),
                        ("l0", ["E2.1"]),
                    ]
                ]
            ),
            cc.Verdicts(claims=[]),
            cc.Rewrites(
                claims=[cc.Rewrite(claim_id=i, text=BAD) for i in ("b0", "s1", "l0")]
            ),
            None,
        ]
    )
    out, report = await cc.ground(content, user=USER, job=JOB, ask=_ask(llm))
    assert (
        out.tailored_experience[0].bullets[0].text
        == "Built React dashboards for the support team"
    )
    assert out.tailored_summary == "I containerised services with Docker."
    assert out.cover_letter.strongest_match == ""
    assert out.cover_letter.gaps_named == ["Gap: x. Prep: y."]
    assert {r["outcome"] for r in report["rejected"]} == {"original text", "dropped"}
    assert (
        all(r["reasons"] for r in report["rejected"]) and len(llm.calls) == 4
    )  # + one letter rewrite


@pytest.mark.anyio
async def test_model_check_rejects_what_the_rules_cannot_see_and_a_good_rewrite_is_used():
    subtle = "Built React dashboards that the support team loved."
    content = _content([subtle], "I containerised services with Docker.", "")
    good = "Made React dashboards for the support team."
    llm = FakeStructuredLLM(
        [
            cc.Attribution(
                claims=[cc.ClaimSources(claim_id="b0", source_ids=["E2.1"])]
            ),
            cc.Verdicts(claims=[cc.Verdict(claim_id="b0", problems=["added outcome"])]),
            cc.Rewrites(claims=[cc.Rewrite(claim_id="b0", text=good)]),
            cc.Verdicts(claims=[cc.Verdict(claim_id="b0", problems=[])]),
        ]
    )
    out, report = await cc.ground(content, user=USER, job=JOB, ask=_ask(llm))
    assert out.tailored_experience[0].bullets[0].text == good
    assert (
        report["rejected"][0]["outcome"] == "rewritten"
        and report["mode"] == "model+code"
    )


@pytest.mark.anyio
async def test_without_the_model_the_rules_still_run():
    out, report = await cc.ground(
        _content([BAD], "", ""), user=USER, job=JOB, ask=_ask(FakeStructuredLLM([]))
    )
    assert (
        out.tailored_experience[0].bullets[0].text
        == "Built React dashboards for the support team"
    )
    assert report["mode"] == "code_only"


def _skills(*items):
    return [ap.SelectedSkillGroup(category="Backend", items=list(items))]


def test_postgresql_and_other_required_skills_survive_and_nothing_is_added():
    out = ap.protect_skills(
        _skills("Python"), CV["skills"], JOB["full_text"], ["Docker"]
    )
    have = {i for g in out for i in g.items}
    listed = {i for g in CV["skills"] for i in g["items"]}
    assert {
        "PostgreSQL",
        "MongoDB",
        "Docker",
        "pytest",
        "GitHub Actions",
        "FastAPI",
        "LangChain",
    } <= have
    assert have <= listed


def test_project_padding_never_invents_ownership():
    for project in CV["projects"]:
        out = ap._fit_project_bullets(
            project, list(project["bullets"]), JOB["full_text"]
        )
        assert not any("owner" in b.lower() or "deploy" in b.lower() for b in out)


@pytest.mark.anyio
async def test_job_keywords_are_extracted_once_per_text_model_and_prompt(mongo_db):
    llm = FakeStructuredLLM([jd_keywords.JobKeywords(terms=["Python", "Docker"])])
    first = await jd_keywords.keywords("Python and Docker", "m", _ask(llm))
    again = await jd_keywords.keywords("Python and Docker", "m", _ask(llm))
    assert first == again == ["Python", "Docker"] and len(llm.calls) == 1


@pytest.mark.parametrize(
    "text,ids",
    [
        (
            "Owned MongoDB schema design and indexing for the billing service, and worked with PostgreSQL alongside it.",
            ["E1.3", "K1"],
        ),
        (
            "Owned MongoDB schema design and indexing for the billing service, shaping how the data is queried.",
            ["E1.3"],
        ),
        (
            "Designed and built REST APIs in FastAPI handling 2 million requests a day.",
            ["E1.1", "K1"],
        ),
    ],
)
def test_claims_that_slipped_through_the_first_live_run(text, ids):
    assert cc.code_problems(text, "bullet", ids, FACTS)


@pytest.mark.anyio
async def test_a_bullet_may_name_its_own_project_and_that_projects_stack():
    content = _content(["x"], "", "")
    content.tailored_experience = []
    text = "Built retrieval for DocSearch, a search over product manuals, in Python."
    content.selected_projects = [ap.SelectedProject(name="DocSearch", bullets=[text])]
    llm = FakeStructuredLLM(
        [
            cc.Attribution(
                claims=[cc.ClaimSources(claim_id="b0", source_ids=["P1.1"])]
            ),
            cc.Verdicts(claims=[]),
        ]
    )
    out, report = await cc.ground(content, user=USER, job=JOB, ask=_ask(llm))
    assert report["rejected"] == [] and out.selected_projects[0].bullets == [text]


@pytest.mark.parametrize(
    "kind,text,ids",
    [
        (
            "summary",
            "Backend engineer with four years of production Python work.",
            ["S"],
        ),
        (
            "bullet",
            "Added an evaluation set of 100 questions to measure retrieval quality.",
            ["P1.2"],
        ),
    ],
)
def test_claims_the_model_check_only_sometimes_caught(kind, text, ids):
    assert cc.code_problems(text, kind, ids, FACTS)


def test_listing_what_the_sources_state_is_not_added_scope():
    text = (
        "I built ingestion and retrieval, including an evaluation set of 100 questions."
    )
    assert cc.code_problems(text, "letter", ["P1.1", "P1.2"], FACTS) == []


def test_a_duration_only_covers_the_tools_in_its_own_clause():
    facts = cc.fact_sheet(USER, JOB)
    ok = "Four years building APIs in Python, and I now build FastAPI services."
    assert cc.code_problems(ok, "letter", ["S", "E1.1"], facts) == []
    bad = "Four years building APIs in FastAPI, and I know Python."
    assert cc.code_problems(bad, "letter", ["S", "E1.1"], facts)


OPENING = "At Contoso I wrote REST integrations with payment and email providers."


def _letter(words):
    return cc.LetterRewrite(
        strongest_match=OPENING,
        concrete_example=" ".join(["I want to move towards AI features."] * words),
        why_this_job="",
        close="",
    )


def _cited(*ids):
    return cc.Attribution(
        claims=[cc.ClaimSources(claim_id=c, source_ids=[s]) for c, s in ids]
    )


@pytest.mark.anyio
async def test_a_letter_that_lost_its_opening_is_rewritten_once_and_rechecked():
    content = _content(
        ["Built React dashboards for the support team."], "", "I mentored juniors."
    )
    new = _letter(40)
    llm = FakeStructuredLLM(
        [
            _cited(("l0", "A")),
            cc.Rewrites(claims=[]),
            new,
            _cited(("l0", "E2.2"), *[(f"l{i}", "A") for i in range(1, 41)]),
            cc.Verdicts(claims=[]),
        ]
    )
    out, report = await cc.ground(content, user=USER, job=JOB, ask=_ask(llm))
    assert out.cover_letter.strongest_match == OPENING
    assert report["letter"] == {
        "rewritten": True,
        "words": cc.letter_words(out.cover_letter),
        "needs_edits": False,
    }


@pytest.mark.anyio
async def test_a_letter_still_short_after_the_rewrite_is_flagged_not_padded():
    content = _content(
        ["Built React dashboards for the support team."], "", "I mentored juniors."
    )
    llm = FakeStructuredLLM(
        [
            _cited(("l0", "A")),
            cc.Rewrites(claims=[]),
            _letter(1),
            _cited(("l0", "E2.2"), ("l1", "A")),
            cc.Verdicts(claims=[]),
        ]
    )
    out, report = await cc.ground(content, user=USER, job=JOB, ask=_ask(llm))
    assert (
        report["letter"]["needs_edits"]
        and report["letter"]["words"] < cc.MIN_LETTER_WORDS
    )
    assert any("cover letter needs editing" in n.lower() for n in out.honest_notes)
    assert len(llm.calls) == 5  # one rewrite, never a second


NURSE = json.loads((Path(__file__).parent / "fixtures" / "sam_nurse.json").read_text())
WARD = cc.fact_sheet(
    {"cv": {"structured": NURSE["cv"]}, "about_me": NURSE["about_me"]}, NURSE["job"]
)
POSTING = [k for k in WARD if k.startswith("J")]


@pytest.mark.parametrize(
    "text,ids",
    [
        (
            "I am applying for the Clinical Nurse Manager 2 post at Lakeside University Hospital.",
            POSTING,
        ),
        ("On a 30-bed ward I ran the quarterly medication safety audits.", ["E2.2"]),
        (
            "I want to bring that mentoring and safety improvement to a manager post.",
            ["E1.2", "E1.3"],
        ),
    ],
)
def test_letter_sentences_that_were_wrongly_rejected(text, ids):
    assert cc.code_problems(text, "letter", ids, WARD) == []


@pytest.mark.parametrize(
    "kind,text,ids",
    [
        (
            "letter",
            "The role involves budgets, and I have led the unit end to end.",
            ["E1.1", *POSTING],
        ),
        (
            "bullet",
            "Ran the quarterly medication safety audits on a 12-bed unit.",
            ["E2.2"],
        ),
        (
            "letter",
            "The posting lists audits; my sources show shift leadership.",
            ["E1.1", *POSTING],
        ),
    ],
)
def test_the_looser_rules_still_reject_additions(kind, text, ids):
    assert cc.code_problems(text, kind, ids, WARD)


def test_calling_work_personal_or_spare_time_needs_a_source():
    assert cc.code_problems(
        "On my own time I ran the quarterly medication safety audits.",
        "letter",
        ["E2.2"],
        WARD,
    )


# AUDIT #16 and #88: facts the user gave were missing from the fact sheet.
def test_skill_notes_and_languages_back_a_claim():
    from services import claim_check as cc

    user = {
        "cv": {"structured": {"languages": ["German (fluent)"]}},
        "skill_overrides": {"Kubernetes": "Ran a 40 node cluster for 3 years"},
    }
    facts = cc.fact_sheet(user, {"title": "Engineer"})
    assert facts["L1"] == "German (fluent)"
    assert facts["O1"] == "Kubernetes: Ran a 40 node cluster for 3 years"
    for line, ids in (
        ("I speak fluent German.", ["L1"]),
        ("I ran a 40 node Kubernetes cluster for 3 years.", ["O1"]),
    ):
        assert cc.code_problems(line, "letter", ids, facts) == []
    assert (
        cc.code_problems(
            "Kubernetes operator with 3 years on clusters.", "summary", ["O1"], facts
        )
        == []
    )
