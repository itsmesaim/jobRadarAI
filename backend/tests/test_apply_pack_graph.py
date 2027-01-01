"""LangGraph apply-pack pipeline end to end with a fake LLM.

Node order: draft -> ats -> (revise if R1/R2 issues) -> humanize. The fake LLM
returns one queued response per node call, in that order."""

import asyncio

import pytest

import services.apply_pack as ap
from services.apply_pack_graph import _HumanizerPass, stream_apply_pack_graph
from tests.conftest import FakeStructuredLLM


def _draft(
    summary="Backend developer shipping FastAPI services.",
    bullet="Built FastAPI services handling 2M requests per day",
):
    return ap.ApplyPackDraft(
        tailored_summary=summary,
        tailored_experience=[
            ap.TailoredRole(
                company="Fictional Labs",
                bullets=[ap.TailoredBullet(text=bullet, has_real_metric=True)],
            )
        ],
        cover_letter=ap.CoverLetterParts(
            strongest_match="I build FastAPI services.",
            concrete_example="At Fictional Labs I built FastAPI services handling 2M requests per day.",
            gaps_named=["I have not used Kubernetes in production yet."],
            close="I would like to help scale your API platform.",
        ),
        selected_projects=[],
        selected_skills=[],
    )


def _critique(*issues):
    return ap.ATSCritique(
        ats_alignment_pct=72,
        ats_keywords_matched=["FastAPI"],
        ats_keywords_missing=["Kubernetes"],
        issues=list(issues),
    )


def _issue(tier, owner, reason):
    return ap.ATSIssue(tier=tier, owner=owner, reason=reason)


def _humanized(d: ap.ApplyPackDraft, **changes):
    return _HumanizerPass(
        tailored_summary=changes.get("summary", "I build FastAPI services."),
        tailored_experience=changes.get("experience", d.tailored_experience),
        cover_letter=d.cover_letter,
    )


async def _run(llm, rounds=1):
    stages, final = [], None
    async for kind, data in stream_apply_pack_graph(
        job_header="ROLE: Backend Engineer",
        jd_block="JD: Python, FastAPI, Kubernetes",
        master_cv="MASTER CV: Fictional Labs, FastAPI, 2M requests per day",
        cv_context="{}",
        llm=llm,
        kwargs={},
        usage_kwargs={
            "user_id": None,
            "provider": "fake",
            "model": "fake",
        },
        max_revise_rounds=rounds,
    ):
        if kind == "stage":
            stages.append(data["stage"])
        else:
            final = data
    return stages, final


@pytest.mark.anyio
async def test_clean_path_skips_revise():
    d = _draft()
    llm = FakeStructuredLLM([d, _critique(), _humanized(d)])
    stages, final = await _run(llm)
    assert stages == ["drafting", "screening", "humanize"]
    assert final["final_summary"] == "I build FastAPI services."
    assert final["ats_alignment_pct"] == 72 and final["ats_keywords_missing"] == [
        "Kubernetes"
    ]
    assert "ATS screen found nothing to fix." in final["ats_fixes"]
    assert final["humanizer_fallback"] == "" and final["ats_unaudited"] is False


@pytest.mark.anyio
async def test_draft_prompt_carries_the_cv_once_not_a_json_copy_too():
    """Cost: the CV was sent twice in the draft call (text and a JSON copy). Once is enough."""
    d = _draft()
    llm = FakeStructuredLLM([d, _critique(), _humanized(d)])
    stages, final = await _run(llm)
    prompt = llm.prompt_text(0)
    assert prompt.count("MASTER CV: Fictional Labs") == 1
    assert "CANDIDATE (JSON)" not in prompt


@pytest.mark.anyio
async def test_r1_issue_routes_through_revise():
    d = _draft()
    revision = ap.ApplyPackRevision(
        **d.model_dump(), ats_fixes=["Moved skills to plain text."]
    )
    llm = FakeStructuredLLM(
        [
            d,
            _critique(_issue("R1", "drafter", "Skills in a table")),
            revision,
            _humanized(d),
        ]
    )
    stages, final = await _run(llm)
    assert stages == ["drafting", "screening", "revising", "humanize"]
    assert "Moved skills to plain text." in final["ats_fixes"]
    revise_prompt = llm.prompt_text(2)
    assert "[R1] Skills in a table" in revise_prompt


def _rev(d, fix):
    return ap.ApplyPackRevision(**d.model_dump(), ats_fixes=[fix])


def _crit(pct, *issues):
    c = _critique(*issues)
    c.ats_alignment_pct = pct
    return c


@pytest.mark.anyio
async def test_loop_rechecks_until_critic_is_satisfied():
    d = _draft()
    llm = FakeStructuredLLM(
        [
            d,
            _crit(50, _issue("R1", "drafter", "Skills in a table")),
            _rev(d, "Fix one."),
            _crit(70, _issue("R2", "drafter", "Missing Docker")),
            _rev(d, "Fix two."),
            _crit(90),  # clean: stop before the cap
            _humanized(d),
        ]
    )
    stages, final = await _run(llm, rounds=3)
    assert stages == [
        "drafting",
        "screening",
        "revising",
        "screening",
        "revising",
        "screening",
        "humanize",
    ]
    assert final["ats_fixes"][:2] == ["Fix one.", "Fix two."]  # fixes from every round
    assert final["ats_alignment_pct"] == 90


@pytest.mark.anyio
async def test_loop_stops_at_the_round_cap():
    d = _draft()
    llm = FakeStructuredLLM(
        [
            d,
            _crit(40, _issue("R1", "drafter", "a"), _issue("R1", "drafter", "b")),
            _rev(d, "Fix one."),
            _crit(55, _issue("R1", "drafter", "c")),
            _rev(d, "Fix two."),
            _humanized(d),  # cap of 2 reached: no third audit
        ]
    )
    stages, _ = await _run(llm, rounds=2)
    assert stages.count("revising") == 2 and stages.count("screening") == 2


@pytest.mark.anyio
async def test_loop_stops_when_a_round_does_not_help():
    d = _draft()
    same = _issue("R1", "drafter", "Skills in a table")
    llm = FakeStructuredLLM(
        [
            d,
            _crit(60, same),
            _rev(d, "Tried."),
            _crit(60, same),  # same issue back, no better score
            _humanized(d),
        ]
    )
    stages, _ = await _run(llm, rounds=3)
    assert stages.count("revising") == 1


@pytest.mark.anyio
async def test_second_round_timeout_keeps_first_fix_and_stops():
    d = _draft()
    llm = FakeStructuredLLM(
        [
            d,
            _crit(50, _issue("R1", "drafter", "a"), _issue("R1", "drafter", "b")),
            _rev(d, "Fix one."),
            _crit(60, _issue("R2", "drafter", "c")),
            asyncio.TimeoutError(),
            _humanized(d),
        ]
    )
    stages, final = await _run(llm, rounds=3)
    assert stages.count("revising") == 2 and stages[-1] == "humanize"
    assert "Fix one." in final["ats_fixes"]


@pytest.mark.anyio
async def test_recheck_timeout_keeps_the_first_audit():
    d = _draft()
    llm = FakeStructuredLLM(
        [
            d,
            _crit(50, _issue("R1", "drafter", "a")),
            _rev(d, "Fix one."),
            asyncio.TimeoutError(),  # the re-check times out
            _humanized(d),
        ]
    )
    _, final = await _run(llm, rounds=3)
    assert final["ats_unaudited"] is False  # it was audited once
    assert "Fix one." in final["ats_fixes"]


@pytest.mark.anyio
async def test_r3_goes_to_humanizer_and_user_issue_to_needs_input():
    d = _draft()
    llm = FakeStructuredLLM(
        [
            d,
            _critique(
                _issue("R3", "humanizer", "Sounds robotic"),
                _issue("R2", "user", "Years of Go?"),
            ),
            _humanized(d),
        ]
    )
    stages, final = await _run(llm)
    assert "revising" not in stages
    assert "Sounds robotic" in llm.prompt_text(2)  # humanizer brief
    assert final["user_questions"] == ["Years of Go?"]
    assert "Needs your input: Years of Go?" in final["final_notes"]


@pytest.mark.anyio
async def test_ats_timeout_ships_unaudited():
    d = _draft()
    llm = FakeStructuredLLM([d, asyncio.TimeoutError(), _humanized(d)])
    stages, final = await _run(llm)
    assert stages == ["drafting", "screening", "humanize"]
    assert final["ats_unaudited"] is True
    assert "The ATS screen did not finish; pack marked unaudited." in final["ats_fixes"]
    assert final["user_questions"] == []  # system timeout is not a user question


@pytest.mark.anyio
async def test_revision_timeout_falls_back_to_draft():
    d = _draft()
    llm = FakeStructuredLLM(
        [
            d,
            _critique(_issue("R2", "drafter", "Missing keyword")),
            asyncio.TimeoutError(),
            _humanized(d),
        ]
    )
    _, final = await _run(llm)
    assert (
        "Revision skipped or not finished; kept the first draft." in final["ats_fixes"]
    )


@pytest.mark.anyio
async def test_humanizer_inventing_a_number_is_reverted():
    d = _draft()
    bad = [
        ap.TailoredRole(
            company="Fictional Labs",
            bullets=[
                ap.TailoredBullet(
                    text="Built FastAPI services handling 9M requests per day",
                    has_real_metric=True,
                )
            ],
        )
    ]
    llm = FakeStructuredLLM([d, _critique(), _humanized(d, experience=bad)])
    _, final = await _run(llm)
    # Only the failing field goes back; summary and letter keep the humanized text.
    assert final["humanizer_reverted_fields"] == ["exp:Fictional Labs"]
    assert final["humanizer_fallback"] == ""
    assert "2M" in final["final_experience"][0]["bullets"][0]["text"]  # original kept
    assert final["final_summary"] == "I build FastAPI services."


@pytest.mark.anyio
async def test_humanizer_timeout_keeps_draft():
    d = _draft()
    llm = FakeStructuredLLM([d, _critique(), asyncio.TimeoutError()])
    _, final = await _run(llm)
    assert final["humanizer_fallback"] == "timeout"
    assert final["final_summary"] == d.tailored_summary


@pytest.mark.anyio
async def test_draft_failure_raises_for_the_ui():
    llm = FakeStructuredLLM([None, None])
    with pytest.raises(ValueError, match="Could not generate apply pack"):
        await _run(llm)


@pytest.mark.anyio
async def test_an_ats_error_ships_the_draft_unaudited_and_a_draft_error_still_fails():
    """A paid draft is not thrown away because the check after it failed (#90)."""
    d = _draft()
    _, final = await _run(
        FakeStructuredLLM([d, RuntimeError("401 bad api key"), _humanized(d)])
    )
    assert final["ats_unaudited"] is True
    with pytest.raises(RuntimeError, match="bad api key"):
        await _run(FakeStructuredLLM([RuntimeError("401 bad api key")]))


@pytest.mark.anyio
async def test_humanizer_plain_word_is_not_a_new_fact():
    d = _draft()
    llm = FakeStructuredLLM(
        [
            d,
            _critique(),
            _humanized(d, summary="I build FastAPI services for backend teams."),
        ]
    )
    _, final = await _run(llm)
    assert final["humanizer_fallback"] == ""


# ── new_facts: sentence punctuation is not a "technical" marker ─────────────

from services.apply_pack_backstops import new_facts  # noqa: E402


@pytest.mark.parametrize(
    "after",
    [
        "I build services for backend teams.",
        "I build services for teams, mostly.",
        "Shipped fast; teams: happy!",
    ],
)
def test_plain_word_at_sentence_end_is_not_a_new_term(after):
    assert new_facts("I build services.", after) == []


@pytest.mark.parametrize(
    "after,term",
    [
        ("I build services with Node.js.", "node.js"),
        ("I build services in C++.", "c++"),
        ("I build services on ASP.NET today.", "asp.net"),
        ("I build services with Kubernetes.", "kubernetes"),
    ],
)
def test_real_new_tech_term_is_still_flagged(after, term):
    assert f"new term: {term}" in new_facts("I build services.", after)
