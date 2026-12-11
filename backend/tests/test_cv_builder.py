"""CV parsing (fake LLM) and apply-pack / tailored-CV guards (pure functions)."""

import json

import pytest

from services import ai_models, cv_parser
from services.apply_pack import (
    SelectedProject,
    SelectedSkillGroup,
    _ensure_matched_strength_skills_survive,
    _fit_project_bullets,
    _lead_with_showcase,
    _strip_emdashes,
    _unbacked_summary_terms,
)
from services.apply_pack_graph import _route_after_ats
from tests.conftest import FakeChatLLM

# ── CV parsing ──────────────────────────────────────────────────────────────

RAW_CV = """Riley Tester
riley.tester@example.com  +44 7700 900123
Python developer. BSc Computer Science, Minor in Mathematics.
"""
PARSED = {
    "name": "Riley Tester",
    "summary": "Python developer",
    "skills": [{"category": "Languages", "items": ["Python"]}],
    "education": [{"degree": "BSc Computer Science"}],
}


@pytest.fixture
def parse_llm(monkeypatch):
    holder = {}

    def make(content):
        holder["llm"] = FakeChatLLM(content)
        return holder["llm"]

    async def one(*a, **k):
        return 1.0

    return holder, make, monkeypatch


async def _parse(parse_llm, content):
    holder, make, mp = parse_llm
    llm = make(content)
    mp.setattr(cv_parser, "get_llm", lambda **k: llm)
    out = await cv_parser.parse_cv_with_llm(RAW_CV)
    return out, llm


@pytest.mark.anyio
async def test_contact_details_never_sent_but_restored(parse_llm):
    out, llm = await _parse(parse_llm, json.dumps(PARSED))
    prompt = "\n".join(m.content for m in llm.calls[0])
    assert "riley.tester@example.com" not in prompt and "7700" not in prompt
    assert "[REDACTED_EMAIL]" in prompt
    assert out["email"] == "riley.tester@example.com"
    assert out["phone"].startswith("+44")


@pytest.mark.anyio
async def test_markdown_fenced_json_is_accepted(parse_llm):
    out, _ = await _parse(parse_llm, "```json\n" + json.dumps(PARSED) + "\n```")
    assert out["name"] == "Riley Tester"


@pytest.mark.anyio
async def test_invalid_json_raises(parse_llm):
    with pytest.raises(ValueError, match="invalid JSON"):
        await _parse(parse_llm, "sorry, I cannot parse this")


@pytest.mark.anyio
async def test_missed_minor_is_flagged(parse_llm):
    out, _ = await _parse(parse_llm, json.dumps(PARSED))
    assert out.get("parse_warnings")


def test_extract_text_plain_and_unsupported():
    assert "hello" in cv_parser.extract_text(b"hello", "txt")
    with pytest.raises(ValueError):
        cv_parser.extract_text(b"x", "exe")


def test_flatten_and_search_skills():
    grouped = [
        {"category": "A", "items": ["Python", "Git"]},
        {"category": "B", "items": ["Go"]},
    ]
    assert cv_parser.flatten_skills(grouped) == ["Python", "Git", "Go"]
    assert cv_parser.flatten_skills(["X", 3]) == ["X"]
    assert cv_parser.search_skills_from_cv(["git", "x" * 40, "Python", "python"]) == [
        "Python"
    ]


# ── tailored CV guards ──────────────────────────────────────────────────────

MASTER = "Skills: Python, FastAPI, MongoDB. Built RadarBot with LangChain."


def test_invented_tool_in_summary_is_flagged():
    unbacked = _unbacked_summary_terms(
        "Backend developer. Shipped services with FastAPI and Flask.", MASTER
    )
    assert unbacked == ["Flask"]


def test_matched_strength_skill_is_added_back():
    out = _ensure_matched_strength_skills_survive(
        [SelectedSkillGroup(category="Backend", items=["FastAPI"])],
        ["Expert MongoDB schema design"],
        [
            {"category": "Data", "items": ["MongoDB"]},
            {"category": "Backend", "items": ["FastAPI"]},
        ],
    )
    assert {g.category: g.items for g in out} == {
        "Backend": ["FastAPI"],
        "Data": ["MongoDB"],
    }


def test_project_bullets_trimmed_and_padded_without_inventing():
    project = {
        "name": "RadarBot",
        "description": "Job search assistant",
        "tech": ["Python", "LangChain"],
        "bullets": ["Indexed 10k jobs", "Cut rating cost 40%"],
    }
    long = [f"bullet {i} unique{i}" for i in range(9)]
    assert len(_fit_project_bullets(project, long, "unrelated jd")) == 5

    padded = _fit_project_bullets(project, ["Indexed 10k jobs"], "unrelated jd")
    assert padded[:2] == ["Indexed 10k jobs", "Cut rating cost 40%"]
    assert "Job search assistant." in padded
    assert len(padded) == 4


def test_showcase_projects_lead_and_fake_names_ignored():
    sel = [SelectedProject(name="B", bullets=[]), SelectedProject(name="A", bullets=[])]
    out = _lead_with_showcase(sel, ["A", "Invented"], [{"name": "A"}, {"name": "B"}])
    assert [p.name for p in out] == ["A", "B"]


def test_emdashes_stripped_recursively():
    out = _strip_emdashes({"a": ["x — y"], "b": 1})
    assert "—" not in json.dumps(out, ensure_ascii=False) and out["b"] == 1


@pytest.mark.parametrize(
    "state,route",
    [
        ({"ats_unaudited": True, "revise_issues": ["x"]}, "humanize"),
        ({"revise_issues": ["missing keyword"]}, "revise"),
        ({}, "humanize"),
    ],
)
def test_apply_pack_graph_routing(state, route):
    config = {"configurable": {"max_revise_rounds": 1}}
    assert _route_after_ats(state, config) == route
