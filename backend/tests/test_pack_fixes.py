"""Fixes found by the live gpt-5.4-nano run (backend, junior, analyst made-up CVs).
Inputs below are the recorded model outputs, not invented ones."""

import copy

import pytest

import services.apply_pack as ap
from services import bullet_review as br
from services import keyword_coverage as kc
from services.pack_quality import banned_phrases, check_pack
from tests.conftest import FakeStructuredLLM
from tests.fixtures.pack_cases import backend_case, junior_case

# ── A1 term list ─────────────────────────────────────────────────────────────
LIVE_MATCHED = [
    "FastAPI",
    "PostgreSQL",
    "Python",
    "REST API design (implied by invoicing service rebuild; no explicit REST wording)",
    "SQL (not explicitly mentioned in draft)",
    "Docker",
    "pytest",
    "GitHub Actions",
    "invoicing service / invoice correction (invoicing rebuild, line item validation)",
    "line item validation (billing errors correction)",
]
LIVE_MISSING = [
    "[Essential] Kubernetes in production",
    "[Essential] SQL (explicit mention)",
    "[Essential] CI/CD (explicit)",
    "[Essential] REST API design (explicit)",
    "[Desirable] Terraform",
    "[Desirable] event streaming",
    "[Desirable] Kubernetes (non-production)",
]


def test_live_backend_term_list_is_cleaned():
    terms = kc.normalize_terms(LIVE_MATCHED + LIVE_MISSING)
    assert terms == [
        "FastAPI",
        "PostgreSQL",
        "Python",
        "REST API design",
        "SQL",
        "Docker",
        "pytest",
        "GitHub Actions",
        "line item validation",
        "Kubernetes",
        "CI/CD",
        "Terraform",
        "event streaming",
    ]


@pytest.mark.parametrize(
    "raw,clean",
    [
        ("[Preferred] Google Analytics", "Google Analytics"),
        ("Git (missing)", "Git"),
        (
            "Power BI (preferred vs nice-to-have depending on JD; here JD says Nice to have: Power BI)",
            "Power BI",
        ),
    ],
)
def test_prefix_and_annotation_stripped(raw, clean):
    assert kc.normalize_terms([raw]) == [clean]


def test_long_phrases_are_dropped_and_dedupe_ignores_case():
    out = kc.normalize_terms(
        [
            "Presenting to a marketing director/stakeholders",
            "3+ years marketing analytics role",
            "sql",
            "SQL",
            "[Essential] SQL",
        ]
    )
    assert out == ["sql"]


@pytest.mark.parametrize(
    "text",
    [
        "Maintained GitHub Actions workflows",
        "Pipelines in GitLab CI",
        "Ran Jenkins builds",
    ],
)
def test_ci_tools_count_toward_ci_cd(text):
    cov = kc.coverage(["CI/CD"], cv_text=text, letter_text="", master_text=text)
    assert cov["in_cv"] == ["CI/CD"]


def test_ci_cd_is_a_gap_when_no_ci_tool_is_there():
    cov = kc.coverage(["CI/CD"], cv_text="Python", letter_text="", master_text="Python")
    assert cov["true_gaps"] == ["CI/CD"]


# ── A2 invented-term checker ─────────────────────────────────────────────────
def _with_letter(case, **fields):
    c = copy.deepcopy(case["content"])
    for k, v in fields.items():
        setattr(c.cover_letter, k, v)
    return c


def test_company_and_title_words_are_not_invented():
    case = junior_case()
    c = _with_letter(
        case,
        strongest_match="You ask for a Junior Frontend Developer who can ship React, and the society site I built is exactly that. Brightside Apps sounds like the right place.",
    )
    kw = dict(master_text=case["master"], structured=case["structured"])
    assert any(
        "apps" in f for f in check_pack(c, **kw)
    )  # sentence-initial words are never checked
    assert not any(
        "invented" in f
        for f in check_pack(
            c, company="Brightside Apps", title="Junior Frontend Developer", **kw
        )
    )


@pytest.mark.parametrize("variant", ["CI/CD", "CI / CD", "(CI/CD)", "CI-CD"])
def test_ci_cd_is_one_term_however_written(variant):
    case = backend_case()
    master = case["master"] + "\nBuilt CI/CD pipelines"
    c = copy.deepcopy(case["content"])
    c.tailored_experience[0].bullets[0].text += f", and I run {variant} pipelines"
    fails = check_pack(c, master_text=master, structured=case["structured"])
    assert not any("invented" in f for f in fails), fails


def test_gap_sentences_may_name_a_missing_tool_but_the_rest_of_the_letter_may_not():
    case = backend_case()
    kw = dict(master_text=case["master"], structured=case["structured"])
    # the gap sentence in the good fixture names Kubernetes: free to do so
    assert not any("kubernetes" in f for f in check_pack(case["content"], **kw))
    # naming it in the close is a claim outside the gap sentence: flagged, as a letter fault
    c = _with_letter(
        case,
        close="I would like to talk about Kubernetes and where I can learn it on the job.",
    )
    assert any(
        "invented (letter)" in f and "kubernetes" in f for f in check_pack(c, **kw)
    )


def test_unrelated_invented_term_is_still_caught():
    case = backend_case()
    c = _with_letter(case, close="I would like to talk about Snowflake pipelines.")
    assert any(
        "snowflake" in f
        for f in check_pack(
            c, master_text=case["master"], structured=case["structured"]
        )
    )


# ── A3 padding ───────────────────────────────────────────────────────────────
JUNIOR_PADDED = [  # recorded live output: 2 real bullets per role, model wrote 3
    ap.TailoredRole(
        company="Corner Cafe",
        bullets=[
            ap.TailoredBullet(
                text="Handled customer orders and the till, by working directly with customers at Corner Cafe.",
                has_real_metric=False,
            ),
            ap.TailoredBullet(
                text="Trained new staff on opening routines, by standardizing the day-start process at Corner Cafe.",
                has_real_metric=False,
            ),
            ap.TailoredBullet(
                text="Used clear communication during order taking and register work, by coordinating in-person tasks at Corner Cafe.",
                has_real_metric=False,
            ),
        ],
    ),
    ap.TailoredRole(
        company="Uni Web Society",
        bullets=[
            ap.TailoredBullet(
                text="Built the society website with React, by creating the Uni Web Society website for members.",
                has_real_metric=False,
            ),
            ap.TailoredBullet(
                text="Ran weekly coding sessions for members, by leading recurring practice sessions as part of the Uni Web Society.",
                has_real_metric=False,
            ),
            ap.TailoredBullet(
                text="Applied React-based web development to deliver a working society site, by implementing the Uni Web Society website with React.",
                has_real_metric=False,
            ),
        ],
    ),
]


def test_padded_bullets_are_removed_two_real_means_two_shown():
    roles, dropped = br.enforce(JUNIOR_PADDED, junior_case()["structured"])
    assert [len(r.bullets) for r in roles] == [2, 2]
    assert len(dropped) == 2
    assert all(
        "communication" not in b.text and "Applied React" not in b.text
        for r in roles
        for b in r.bullets
    )


def test_every_kept_bullet_has_a_source_line():
    roles, _ = br.enforce(JUNIOR_PADDED, junior_case()["structured"])
    out = br.review(roles, junior_case()["structured"], junior_case()["master"], [])
    assert all(b["source"] for b in out["bullets"])


def test_unsourced_bullet_dropped_even_when_role_has_room():
    s = {
        "experience": [
            {
                "company": "A",
                "bullets": [
                    "Built billing API in FastAPI",
                    "Wrote tests in pytest",
                    "Ran standups",
                ],
            }
        ]
    }
    r = [
        ap.TailoredRole(
            company="A",
            bullets=[
                ap.TailoredBullet(
                    text="Built the billing API in FastAPI", has_real_metric=False
                ),
                ap.TailoredBullet(
                    text="Led a team of fifty engineers across three continents",
                    has_real_metric=False,
                ),
            ],
        )
    ]
    roles, dropped = br.enforce(r, s)
    assert [b.text for b in roles[0].bullets] == [
        "Built the billing API in FastAPI"
    ] and len(dropped) == 1


def test_enforce_never_empties_a_role():
    s = {"experience": [{"company": "A", "bullets": ["Built billing API in FastAPI"]}]}
    r = [
        ap.TailoredRole(
            company="A",
            bullets=[
                ap.TailoredBullet(
                    text="Completely different invented thing", has_real_metric=False
                )
            ],
        )
    ]
    roles, _ = br.enforce(r, s)
    assert (
        roles[0].bullets and roles[0].bullets[0].text == "Built billing API in FastAPI"
    )


# ── A4 missing titles ────────────────────────────────────────────────────────
def test_master_text_never_prints_none_for_missing_title():
    user = {
        "cv": {
            "structured": {
                "name": "X",
                "experience": [
                    {"company": "Fictional Labs", "bullets": ["Did a thing"]},
                    {
                        "company": "Acme",
                        "title": "Dev",
                        "start": "2020",
                        "end": "2022",
                        "bullets": ["Did more"],
                    },
                ],
            }
        }
    }
    text = ap._format_master_cv(user)
    assert "None" not in text
    assert "Fictional Labs" in text and "Dev @ Acme (2020 - 2022)" in text


def test_pack_text_never_prints_none_for_missing_title():
    case = backend_case()
    text = ap.format_apply_pack(
        {"title": "Dev", "company": "Acme"}, {}, case["content"], {}
    )
    assert "None" not in text


def test_tex_has_no_none_or_role_placeholder_without_title():
    from services.cv_latex_boilerplate import assemble_tailored_tex

    case = backend_case()
    user = {"name": "X", "cv": {"structured": {"name": "X", **case["structured"]}}}
    tex, _ = assemble_tailored_tex(
        user, {"title": "Dev", "company": "Acme"}, case["content"]
    )
    assert "None" not in tex and "textbf{Role}" not in tex and "Fictional Labs" in tex


# ── A5 humanizer text hidden ─────────────────────────────────────────────────
@pytest.mark.anyio
async def test_humanizer_fallback_is_logged_but_not_shown(capsys):
    import asyncio
    from tests.test_apply_pack_graph import _critique, _draft, _humanized, _run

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
    for second in (_humanized(d, experience=bad), asyncio.TimeoutError()):
        _, final = await _run(FakeStructuredLLM([d, _critique(), second]))
        shown = " ".join(final["ats_fixes"] + final["final_notes"]).lower()
        assert "pre-humanize" not in shown and "revert" not in shown
        if final["humanizer_fallback"] == "timeout":
            assert "humanizer" not in shown
        else:  # only the failing field went back, the rest was humanized
            assert (
                final["humanizer_fallback"] == "" and final["humanizer_reverted_fields"]
            )
    out = capsys.readouterr().out.lower()
    assert "humanizer reverted" in out and "timed out" in out


# ── A6 banned phrases ────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    "text,hit",
    [
        ("which aligns with your need for React", "aligns with"),
        ("This aligns directly with the role", "aligns"),
        ("I am passionate about backend work", "passionate about"),
        ("I look forward to hearing from you", "look forward"),
    ],
)
def test_banned_phrases_found(text, hit):
    assert any(hit in h for h in banned_phrases(text))


def test_clean_text_has_no_banned_phrase():
    assert (
        banned_phrases("I built the society site in React and ran coding sessions.")
        == []
    )


def _stream_llm(letters):
    from services.apply_pack_graph import _HumanizerPass

    case = junior_case()
    d = ap.ApplyPackDraft(
        tailored_summary="Junior web developer.",
        tailored_experience=case["content"].tailored_experience,
        cover_letter=letters[0],
        selected_projects=[],
        selected_skills=case["content"].selected_skills,
    )
    crit = ap.ATSCritique(
        ats_alignment_pct=50,
        ats_keywords_matched=["React"],
        ats_keywords_missing=["TypeScript"],
        issues=[],
    )
    hum = _HumanizerPass(
        tailored_summary=d.tailored_summary,
        tailored_experience=d.tailored_experience,
        cover_letter=letters[0],
    )
    return case, FakeStructuredLLM([d, crit, hum, *letters[1:]])


async def _stream(case, llm, monkeypatch):
    from services.ai_models import ModelFallbackLLM, PickedModel

    async def pick(user, purpose, make):
        return PickedModel(ModelFallbackLLM(llm, None, "apply_pack"), "fake", "fake")

    async def brief(*a, **k):
        return "brief"

    monkeypatch.setattr(ap, "pick_llm", pick)
    monkeypatch.setattr(ap, "generate_job_brief", brief)
    user = {"_id": "u", "cv": {"structured": {"name": "R", **case["structured"]}}}
    job = {
        "_id": "j",
        "title": "Junior Frontend Developer",
        "company": "Brightside Apps",
        "full_text": "React JavaScript TypeScript " * 10,
    }
    done = None
    async for kind, data in ap.generate_apply_pack_stream(
        job, user, {"score": 7, "matched_strengths": []}
    ):
        if kind == "done":
            done = data
    return done


BAD = ap.CoverLetterParts(
    strongest_match="My React work aligns with your needs.",
    concrete_example=(
        "I built and maintained the Uni Web Society website in React, and I ran weekly coding sessions where members asked me about components and state. Explaining it to beginners made me clearer about my own code, and the site is still used by the society today. Handling customer orders at Corner Cafe taught me to stay calm when the queue gets long and to explain things simply. I like work where I can see who uses what I build, and I learn quickly from feedback."
    ),
    gaps_named=["I have not used TypeScript on a team."],
    close="I would like to help.",
)
GOOD = ap.CoverLetterParts(
    strongest_match="I build React interfaces.",
    concrete_example=(
        "I built and maintained the Uni Web Society website in React, and I ran weekly coding sessions where members asked me about components and state. Explaining it to beginners made me clearer about my own code, and the site is still used by the society today. Handling customer orders at Corner Cafe taught me to stay calm when the queue gets long and to explain things simply. I like work where I can see who uses what I build, and I learn quickly from feedback."
    ),
    gaps_named=["I have not used TypeScript on a team."],
    close="I would like to help.",
)


@pytest.mark.anyio
async def test_banned_phrase_triggers_exactly_one_retry_and_is_replaced(monkeypatch):
    case, llm = _stream_llm([BAD, GOOD])
    done = await _stream(case, llm, monkeypatch)
    assert len(llm.calls) == 4  # draft, ats, humanize, ONE cover retry
    assert "aligns" not in done["pack"].lower()
    assert "cliche: aligns with" in llm.prompt_text(3).lower()


@pytest.mark.anyio
async def test_retry_is_not_repeated_when_it_still_fails(monkeypatch):
    case, llm = _stream_llm([BAD, BAD])
    done = await _stream(case, llm, monkeypatch)
    assert len(llm.calls) == 4
    assert done["content"]["cover_letter"]["strongest_match"]  # shipped, not blanked


@pytest.mark.anyio
async def test_clean_letter_costs_no_retry(monkeypatch):
    case, llm = _stream_llm([GOOD])
    await _stream(case, llm, monkeypatch)
    assert len(llm.calls) == 3


# ── A7 blank why_this_job ────────────────────────────────────────────────────
@pytest.mark.anyio
async def test_no_blank_line_when_why_this_job_is_empty(monkeypatch):
    case, llm = _stream_llm([GOOD])
    done = await _stream(case, llm, monkeypatch)
    letter = (
        done["pack"]
        .split("COVER LETTER:")[1]
        .split("GAPS AND PREP")[0]
        .split("ATS SCREENING")[0]
        .split("HONEST NOTES")[0]
    )
    body = [l for l in letter.splitlines()[1:] if l.strip() or False]
    assert all(l.strip() for l in body)
    assert letter.count("\n\n") <= 1


# ── humanizer integrity: gap-sentence terms are not "new terms" ──────────────
from services.apply_pack_backstops import (
    humanizer_integrity_failures as _hif,
)  # noqa: E402


def _pack(
    strongest="I build FastAPI services.",
    gaps=("I have not used Kubernetes yet.",),
    exp="Built FastAPI services",
):
    return {
        "tailored_summary": "Backend developer.",
        "tailored_experience": [{"company": "Acme", "bullets": [{"text": exp}]}],
        "cover_letter": {
            "strongest_match": strongest,
            "concrete_example": "At Acme I shipped APIs.",
            "gaps_named": list(gaps),
            "close": "Happy to talk.",
        },
    }


@pytest.mark.parametrize(
    "gap",
    [
        "I have not used SQL or CI/CD in production, though I work with Docker daily.",
        "My CV has no REST API design work, Git team workflows or Jest tests yet.",
        "I have not used Terraform; my deployments use Docker.",
    ],
)
def test_terms_named_in_a_gap_sentence_are_not_new_terms(gap):
    assert _hif(_pack(), _pack(gaps=[gap])) == []


def test_same_term_claimed_outside_a_gap_sentence_is_still_new():
    fails = _hif(
        _pack(),
        _pack(
            strongest="I build FastAPI services with Terraform.",
            gaps=["I have not used Terraform."],
        ),
    )
    assert any("terraform" in f for f in fails)


def test_numbers_in_a_gap_sentence_are_still_checked():
    fails = _hif(_pack(), _pack(gaps=["I have 9 years of Kubernetes."]))
    assert any("new number: 9" in f for f in fails)


def test_hyphenated_compound_of_a_known_term_is_not_new():
    assert _hif(_pack(), _pack(strongest="I build FastAPI-based services.")) == []
    assert not any(
        "react-based" in f
        for f in check_pack(
            junior_case()["content"].model_copy(
                update={
                    "tailored_summary": "Junior developer on React-based interfaces."
                }
            ),
            master_text=junior_case()["master"],
            structured=junior_case()["structured"],
        )
    )


@pytest.mark.anyio
async def test_good_humanize_pass_with_gap_terms_is_kept_not_reverted():
    from services.apply_pack_graph import _HumanizerPass
    from tests.test_apply_pack_graph import _critique, _draft, _run

    d = _draft()
    cl = d.cover_letter.model_copy(
        update={
            "gaps_named": [
                "I have not used SQL, Git team workflows or CI/CD in production yet."
            ]
        }
    )
    h = _HumanizerPass(
        tailored_summary=d.tailored_summary,
        tailored_experience=d.tailored_experience,
        cover_letter=cl,
    )
    _, final = await _run(FakeStructuredLLM([d, _critique(), h]))
    assert final["humanizer_fallback"] == "" and final["humanizer_reverted"] is False
    assert "SQL" in final["final_cover_letter"]["gaps_named"][0]
