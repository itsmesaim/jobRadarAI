"""Limits such as "(familiar)" are kept, clear word
pairs match, and CV parts that had no place are kept or reported."""

import json
from types import SimpleNamespace

import pytest

from services import apply_pack as ap
from services import cv_parser
from services import keyword_coverage as kc
from services.cv_latex_boilerplate import assemble_tailored_tex, personalize_boilerplate
from services.pack_fix import autofix, letter_faults, tidy
from services.pack_quality import check_pack
from tests.fixtures.pack_cases import junior_case

# ── The limit the CV puts on a skill ────────────────────────────────────
CV_LINES = (
    "Databases: MongoDB, PostgreSQL (familiar), Supabase (Postgres, RLS), MySQL (BEng "
    "subject and production use)\n"
    "ML: scikit-learn (supervised learning), Jupyter; PyTorch and TensorFlow (BEng "
    "coursework, not deployed work)\n"
    "Languages: Go - basic, Python\n"
)


@pytest.mark.parametrize(
    "item,ships",
    [
        ("PostgreSQL", "PostgreSQL (familiar)"),
        ("Postgres", "Postgres (familiar)"),
        ("PostgreSQL (familiar)", "PostgreSQL (familiar)"),
        ("PostgreSQL (expert)", "PostgreSQL (familiar)"),
        ("PyTorch", "PyTorch (BEng coursework, not deployed work)"),
        ("TensorFlow", "TensorFlow (BEng coursework, not deployed work)"),
        ("Go", "Go (basic)"),
        ("MySQL", "MySQL"),
        ("scikit-learn", "scikit-learn"),
        ("MongoDB", "MongoDB"),
        ("Python", "Python"),
        ("Kafka", None),
    ],
)
def test_a_limit_in_the_cv_stays_on_the_skill(item, ships):
    assert kc.clean_skill(item, CV_LINES) == ships


def test_a_limited_skill_ships_once_with_its_limit():
    groups = [
        ap.SelectedSkillGroup(
            category="Databases",
            items=["PostgreSQL", "PostgreSQL (familiar)", "MongoDB"],
        )
    ]
    kept, removed = ap.strip_unbacked_skills(groups, CV_LINES)
    assert kept[0].items == ["PostgreSQL (familiar)", "MongoDB"] and not removed


def _limited_case():
    case = junior_case()
    structured = json.loads(json.dumps(case["structured"]))
    structured["skills"].append(
        {"category": "Databases", "items": ["PostgreSQL (familiar)"]}
    )
    content = case["content"].model_copy(deep=True)
    content.selected_skills = [
        *content.selected_skills,
        ap.SelectedSkillGroup(category="Databases", items=["PostgreSQL"]),
    ]
    return content, structured, case["master"] + "\nDatabases: PostgreSQL (familiar)"


def test_the_pdf_of_an_old_pack_keeps_the_limit():
    content, structured, _ = _limited_case()
    tex, _ = assemble_tailored_tex({"cv": {"structured": structured}}, {}, content)
    assert "PostgreSQL (familiar)" in tex


def test_the_quality_gate_puts_a_lost_limit_back():
    content, structured, master = _limited_case()
    kw = dict(master_text=master, structured=structured)
    fails = check_pack(content, **kw)
    assert "skill not in master CV: PostgreSQL" in fails
    fixed, _ = autofix(content, fails, master_cv=master, structured=structured)
    assert fixed.selected_skills[-1].items == ["PostgreSQL (familiar)"]


@pytest.mark.parametrize(
    "text,over",
    [
        ("Strong PostgreSQL skills.", True),
        ("I bring extensive React and Postgres experience.", True),
        ("I am a PostgreSQL expert.", True),
        ("Strong Python developer, familiar with PostgreSQL.", False),
        ("I used PostgreSQL for a store.", False),
        ("Strong Python skills.", False),
    ],
)
def test_strong_words_on_a_limited_skill_are_an_overclaim(text, over):
    assert bool(kc.overclaims(text, CV_LINES)) is over


def test_an_overclaim_leaves_the_summary_and_is_reported_in_the_letter():
    content, structured, master = _limited_case()
    content.tailored_summary = (
        "Junior web developer who built a React site. Strong PostgreSQL skills."
    )
    content.cover_letter.close = "I bring strong PostgreSQL skills."
    fails = check_pack(content, master_text=master, structured=structured)
    fixed, _ = autofix(content, fails, master_cv=master, structured=structured)
    assert fixed.tailored_summary == "Junior web developer who built a React site."
    assert any("PostgreSQL" in f for f in letter_faults(fails))


def test_the_pack_prompt_asks_to_keep_limits():
    assert "(familiar)" in ap.DRAFT_SYSTEM_PROMPT


# ── Repeated sentence, small first letter ───────────────────────────────
def test_a_repeated_sentence_ships_once_and_text_starts_with_a_capital():
    content = junior_case()["content"].model_copy(deep=True)
    cl = content.cover_letter
    cl.strongest_match = "i built the React site. It is still used."
    cl.close = "It is still used. I can start in May."
    content.tailored_summary = "junior web developer. I like React. I like React."
    content.tailored_experience[0].bullets[0].text = "npm packages kept up to date"
    content.tailored_experience[0].bullets[1].text = "built the site in React"
    out = tidy(content)
    assert (
        out.cover_letter.strongest_match == "I built the React site. It is still used."
    )
    assert out.cover_letter.close == "I can start in May."
    assert out.tailored_summary == "Junior web developer. I like React."
    assert [b.text for b in out.tailored_experience[0].bullets[:2]] == [
        "npm packages kept up to date",
        "Built the site in React",
    ]


# ── Clear word pairs ────────────────────────────────────────────────────
@pytest.mark.parametrize(
    "asked,cv,match",
    [
        ("containers", "Docker, Docker Compose", True),
        ("containerization", "Docker", True),
        ("web services", "REST APIs in FastAPI", True),
        ("web applications", "Built 10 web apps", True),
        ("WebSockets", "Socket.IO", True),
        ("version control", "Git, GitHub", True),
        ("NoSQL", "MongoDB", True),
        # not the same thing
        ("Docker", "containers", False),
        ("Socket.IO", "WebSockets", False),
        ("Kubernetes", "Docker", False),
        ("web services", "Built 10 web apps", False),
        ("containers", "Vercel", False),
        ("MongoDB", "NoSQL", False),
    ],
)
def test_clear_pairs_only(asked, cv, match):
    assert kc.term_in_text(asked, cv) is match
    cov = kc.coverage([asked], cv_text="", letter_text="", master_text=cv)
    assert (cov["true_gaps"] == []) is match


# ── What the CV reader did not keep ─────────────────────────────────────
RAW = """RILEY TESTER
SKILLS
Databases: MongoDB, PostgreSQL (familiar)
ML: PyTorch and TensorFlow (BEng
coursework, not deployed work)
EXPERIENCE
Engineer, Acme, 2021 - Present
Leadership
Technical Lead, Algo Club
EDUCATION
MSc Computing, Griffith College, 2024 - 2025
Dissertation: Threat Detection for 6G Networks
"""


async def _read(monkeypatch, answer):
    class Model:
        model = "fake"

        async def ainvoke(self, messages):
            return SimpleNamespace(content=json.dumps(answer), usage_metadata=None)

    async def pick(*a, **k):
        return SimpleNamespace(llm=Model(), provider="openai", model="fake")

    monkeypatch.setattr(cv_parser, "pick_llm", pick)
    return (await cv_parser.process_cv(RAW.encode(), "txt"))[1]


def _answer(**over):
    return {
        "name": "Riley Tester",
        "skills": [{"category": "All", "items": ["MongoDB", "PostgreSQL", "PyTorch"]}],
        "experience": [{"title": "Engineer", "company": "Acme", "bullets": []}],
        "education": [{"degree": "MSc Computing", "institution": "Griffith College"}],
        **over,
    }


@pytest.mark.anyio
async def test_a_limit_the_model_dropped_is_put_back(monkeypatch):
    cv = await _read(monkeypatch, _answer())
    assert cv["skills"][0]["items"] == [
        "MongoDB",
        "PostgreSQL (familiar)",
        "PyTorch (BEng coursework, not deployed work)",
    ]


@pytest.mark.anyio
async def test_a_lost_dissertation_or_leadership_role_is_reported(monkeypatch):
    warnings = " ".join((await _read(monkeypatch, _answer())).get("parse_warnings", []))
    assert "dissertation" in warnings and "leadership" in warnings
    kept = _answer(
        experience=[
            {"title": "Engineer", "company": "Acme", "kind": "job"},
            {"title": "Technical Lead", "company": "Algo Club", "kind": "leadership"},
        ],
        education=[
            {
                "degree": "MSc Computing",
                "institution": "Griffith College",
                "dissertation": "Threat Detection for 6G Networks",
            }
        ],
    )
    assert "parse_warnings" not in await _read(monkeypatch, kept)


def test_the_reader_is_told_where_they_go():
    p = cv_parser.SYSTEM_PROMPT
    assert '"kind"' in p and '"dissertation"' in p and "concise" not in p


def test_leadership_and_dissertation_reach_the_pack_and_the_pdf():
    structured = {
        "name": "Riley",
        "experience": [
            {"title": "Technical Lead", "company": "Algo Club", "kind": "leadership"}
        ],
        "education": [
            {"degree": "MSc", "institution": "G", "dissertation": "Threats & 6G"}
        ],
    }
    user = {"cv": {"structured": structured}}
    master = ap._format_master_cv(user)
    assert "leadership role, not a job" in master and "Threats & 6G" in master
    assert r"Dissertation: Threats \& 6G" in personalize_boilerplate(user)
