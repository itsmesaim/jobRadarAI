"""Tailoring is choosing and ordering; wording changes only to use the job's term."""

import json
from pathlib import Path

import re

import pytest

import services.apply_pack as ap
from services import claim_check as cc
from services import tailoring
from tests.conftest import FakeStructuredLLM

CASE = json.loads((Path(__file__).parent / "fixtures" / "alex_sample.json").read_text())
CV, JOB = CASE["cv"], CASE["job"]
USER = {"cv": {"structured": CV}, "about_me": CASE["about_me"]}
E1 = CV["experience"][0]["bullets"]
TERMS = ["Python", "FastAPI", "Docker", "CI", "automated testing", "LangChain"]


def _content(bullets, projects=(), letter=None):
    return ap.ApplyPackContent(
        ats_alignment_pct=0,
        ats_keywords_matched=[],
        ats_keywords_missing=[],
        tailored_experience=[
            ap.TailoredRole(
                company="Northwind Labs",
                bullets=[
                    ap.TailoredBullet(text=b, has_real_metric=True) for b in bullets
                ],
            )
        ],
        cover_letter=ap.CoverLetterParts(
            **{
                "strongest_match": "",
                "concrete_example": "",
                "close": "",
                "gaps_named": [],
                **(letter or {}),
            }
        ),
        selected_projects=[
            ap.SelectedProject(name=n, bullets=list(b)) for n, b in projects
        ],
    )


def _texts(content):
    return [b.text for r in content.tailored_experience for b in r.bullets]


def test_a_rewording_without_a_new_job_term_goes_back_to_the_source():
    embellished = E1[1] + ", which the whole team noticed."
    out = tailoring.keep_source_wording(_content([embellished]), CV, TERMS)
    assert _texts(out) == [E1[1]]


def test_a_rewording_that_uses_the_job_term_is_kept():
    reworded = "Added automated testing with pytest and GitHub Actions CI for five repositories"
    out = tailoring.keep_source_wording(_content([reworded]), CV, TERMS)
    assert _texts(out) == [reworded]


def test_two_rewrites_of_one_source_ship_once():
    out = tailoring.keep_source_wording(_content([E1[0], E1[0] + " daily"]), CV, TERMS)
    assert _texts(out) == [E1[0]]


@pytest.mark.anyio
async def test_ranking_follows_a_complete_list_of_ids():
    content = _content(
        [E1[0], E1[1]],
        [
            ("DocSearch", ["Built ingestion and retrieval with LangChain and FAISS"]),
            ("Ledger", ["Built the API and web client"]),
        ],
    )
    llm = FakeStructuredLLM(
        [
            tailoring.Ranking(
                bullet_ids=["B2", "B1", "B4", "B3"], project_ids=["P2", "P1"]
            )
        ]
    )
    out, used = await tailoring.rank(content, CV, JOB["full_text"], [], _ask(llm))
    assert _texts(out) == [E1[1], E1[0]]
    assert [p.name for p in out.selected_projects] == ["Ledger", "DocSearch"]
    assert used == {"bullets": "model", "projects": "model"}
    assert "measurable results" in llm.calls[-1][0]


@pytest.mark.parametrize("ids", [["B2"], ["B2", "B2"], ["B2", "B9"], []])
@pytest.mark.anyio
async def test_an_incomplete_or_unknown_id_list_keeps_the_cv_order(ids):
    content = _content([E1[2], E1[0]])  # the writer's order is not the CV's
    llm = FakeStructuredLLM([tailoring.Ranking(bullet_ids=ids, project_ids=[])])
    out, used = await tailoring.rank(content, CV, JOB["full_text"], [], _ask(llm))
    assert _texts(out) == [E1[0], E1[2]]
    assert used["bullets"] == "original"


@pytest.mark.anyio
async def test_a_showcase_project_still_leads():
    content = (
        _content([], [("DocSearch", ["x"]), ("Ledger", ["y"])])
        if False
        else _content(
            [E1[0]],
            [
                ("DocSearch", ["Added an evaluation set of 100 questions"]),
                ("Ledger", ["Built the API and web client"]),
            ],
        )
    )
    llm = FakeStructuredLLM(
        [tailoring.Ranking(bullet_ids=["B1", "B2", "B3"], project_ids=["P1", "P2"])]
    )
    out, _ = await tailoring.rank(content, CV, JOB["full_text"], ["Ledger"], _ask(llm))
    assert [p.name for p in out.selected_projects] == ["Ledger", "DocSearch"]


@pytest.mark.anyio
async def test_a_sentence_that_only_restates_the_posting_is_removed_with_its_follower():
    opening = "At Northwind Labs I built FastAPI services for heavy traffic."
    posting = "Your posting asks for Docker and automated testing."
    follower = "It also lists retrieval work as preferred."
    llm = FakeStructuredLLM(
        [
            _cited(("l0", ["E1.1"]), ("l1", ["J1"]), ("l2", ["J1"])),
            cc.Verdicts(claims=[]),
            None,
        ]
    )
    content = _content(
        [E1[0]],
        letter={"strongest_match": opening, "why_this_job": f"{posting} {follower}"},
    )
    out, report = await cc.ground(content, user=USER, job=JOB, ask=_ask(llm))
    assert (out.cover_letter.strongest_match, out.cover_letter.why_this_job) == (
        opening,
        "",
    )
    assert [r["reasons"][0] for r in report["rejected"]] == [
        "only restates the posting"
    ] * 2


@pytest.mark.anyio
async def test_a_sentence_depending_on_a_removed_one_is_reworded_to_stand_alone():
    posting = "Your posting asks for Docker."
    follower = "There I containerised services with Docker."
    fixed = "At Contoso I containerised services with Docker."
    llm = FakeStructuredLLM(
        [
            _cited(("l0", ["J1"]), ("l1", ["E2.3"])),
            cc.Verdicts(claims=[]),
            cc.Rewrites(claims=[cc.Rewrite(claim_id="l1", text=fixed)]),
            cc.Verdicts(claims=[]),
            None,
        ]
    )
    content = _content(
        [E1[0]], letter={"strongest_match": posting, "concrete_example": follower}
    )
    out, _ = await cc.ground(content, user=USER, job=JOB, ask=_ask(llm))
    assert out.cover_letter.concrete_example == fixed


@pytest.mark.anyio
async def test_the_report_gives_the_sources_of_each_checked_sentence():
    line = "I want to move towards AI features."
    llm = FakeStructuredLLM([_cited(("l0", ["A"])), cc.Verdicts(claims=[]), None])
    _, report = await cc.ground(
        _content([E1[0]], letter={"close": line}), user=USER, job=JOB, ask=_ask(llm)
    )
    assert report["sources"][cc._norm(line)] == ["A"]


def test_no_filler_bullets_are_added():
    for project in CV["projects"]:
        assert (
            ap._fit_project_bullets(project, list(project["bullets"]), "")
            == project["bullets"]
        )
    assert (
        ap._fit_project_bullets(
            {"name": "X", "description": "An app", "tech": ["Go"]}, [], ""
        )
        == []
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


def _cited(*pairs):
    return cc.Attribution(
        claims=[cc.ClaimSources(claim_id=c, source_ids=list(s)) for c, s in pairs]
    )


@pytest.mark.anyio
async def test_a_job_duty_claimed_without_a_cv_source_is_rejected():
    line = "The posting asks for code review, which matches what I have done."
    llm = FakeStructuredLLM(
        [
            _cited(("l0", ["J1"])),
            cc.Verdicts(
                claims=[
                    cc.Verdict(
                        claim_id="l0",
                        problems=[],
                        duties=[cc.Duty(duty="code review", source_id="J1")],
                    )
                ]
            ),
            cc.Rewrites(claims=[]),
        ]
    )
    out, report = await cc.ground(
        _content([E1[0]], letter={"strongest_match": line}),
        user=USER,
        job=JOB,
        ask=_ask(llm),
    )
    assert out.cover_letter.strongest_match == ""
    assert "code review" in report["rejected"][0]["reasons"][0]


@pytest.mark.anyio
async def test_the_letter_makes_each_point_once():
    first = "At Northwind Labs I built FastAPI services for heavy traffic."
    again = "My FastAPI services at Northwind Labs are the thing to mention."
    close = "I would like to talk about those services."
    llm = FakeStructuredLLM(
        [
            _cited(("l0", ["E1.1"]), ("l1", ["E1.1"]), ("l2", ["E1.1"])),
            cc.Verdicts(claims=[]),
            None,
        ]
    )
    content = _content(
        [E1[0]],
        letter={"strongest_match": first, "concrete_example": again, "close": close},
    )
    out, report = await cc.ground(content, user=USER, job=JOB, ask=_ask(llm))
    letter = out.cover_letter
    assert (letter.strongest_match, letter.concrete_example, letter.close) == (
        first,
        "",
        close,
    )


@pytest.mark.anyio
async def test_a_short_letter_with_an_opening_is_not_flagged_when_it_is_long_enough_to_send():
    line = " ".join(
        ["At Northwind Labs I built FastAPI services."]
        + ["I want to move towards AI features."] * 14
    )
    content = _content([E1[0]], letter={"strongest_match": line})
    ids = [("l0", ["E1.1"])] + [(f"l{i}", ["A"]) for i in range(1, 15)]
    llm = FakeStructuredLLM([_cited(*ids), cc.Verdicts(claims=[]), None])
    out, report = await cc.ground(content, user=USER, job=JOB, ask=_ask(llm))
    assert 90 <= report["letter"]["words"] < 180
    assert not report["letter"]["needs_edits"] and out.honest_notes == []


def test_a_project_with_no_bullets_has_no_empty_list_in_the_pdf():
    from services.cv_latex_boilerplate import assemble_tailored_tex

    cv = {**CV, "projects": [{**CV["projects"][1], "bullets": []}]}
    content = _content([E1[0]], [("Ledger", [])])
    tex, _ = assemble_tailored_tex({"cv": {"structured": cv}}, JOB, content)
    assert "Ledger" in tex and "\\begin{itemize}\n\n\\end{itemize}" not in tex


def test_a_sentence_about_the_candidate_cannot_borrow_the_postings_words():
    facts = cc.fact_sheet(USER, JOB)
    line = "Your posting asks for APIs owned end to end, and my work covers that."
    cited = ["E1.3", *[k for k in facts if k.startswith("J")]]
    assert cc.code_problems(line, "letter", cited, facts)
    assert (
        cc.code_problems(
            "The posting asks for APIs owned end to end.", "letter", cited, facts
        )
        == []
    )


def test_a_rewording_that_wraps_the_whole_source_is_still_that_source():
    wrapped = "Ledger is an expense tracker built with TypeScript, React and PostgreSQL, and I built the API and web client."
    source = CV["projects"][1]["bullets"][0]
    content = _content([E1[0]], [("Ledger", [wrapped, source])])
    out = tailoring.keep_source_wording(content, CV, TERMS)
    assert out.selected_projects[0].bullets == [source]
