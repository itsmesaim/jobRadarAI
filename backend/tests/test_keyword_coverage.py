"""Keyword coverage is measured in code, not guessed by the model."""

import pytest

from services import keyword_coverage as kc


@pytest.mark.parametrize(
    "term,text",
    [
        ("CI/CD", "Built ci cd pipelines on GitHub Actions"),
        ("CI/CD", "Owned the CI-CD process"),
        ("Node.js", "REST services in NodeJS and Express"),
        ("Node.js", "Wrote Node JS scripts"),
        ("Kubernetes", "Deployed to k8s clusters"),
        ("k8s", "Ran Kubernetes in production"),
        ("REST APIs", "Designed a REST API for billing"),
        ("machine learning", "Applied machine-learning models"),
        ("PostgreSQL", "Tuned Postgres queries"),
        ("C++", "Wrote C++ services"),
        ("C#", "Built C# desktop tools"),
        ("Power BI", "Dashboards in power bi"),
    ],
)
def test_term_found(term, text):
    assert kc.term_in_text(term, text)


@pytest.mark.parametrize(
    "term,text",
    [
        ("Java", "Wrote JavaScript front ends"),
        ("C", "Led the cloud platform team"),
        ("Go", "Governance and going live"),
        ("SQL", "Used NoSQL stores"),
        ("React", "Reactive programming"),
        ("Python", "Monty Pythonesque"),
    ],
)
def test_term_not_a_false_match(term, text):
    assert not kc.term_in_text(term, text)


def test_normalize_terms_cleans_dedupes_and_drops_noise():
    raw = [
        "Python",
        "python",
        "mobile-first development (web only, does not cover native mobile)",
        "  Docker  ",
        "",
        "x" * 90,
        "AWS (EC2, S3)",
    ]
    assert kc.normalize_terms(raw) == [
        "Python",
        "mobile-first development",
        "Docker",
        "AWS",
    ]


MASTER = "Python FastAPI Docker PostgreSQL Kubernetes CI/CD pipelines, Power BI reports"


def test_coverage_splits_found_dropped_and_true_gaps():
    terms = ["Python", "Docker", "Kubernetes", "Terraform", "Power BI"]
    cov = kc.coverage(
        terms,
        cv_text="Built Python services in Docker",
        letter_text="I have shipped Power BI dashboards",
        master_text=MASTER,
    )
    assert cov["total"] == 5
    assert cov["in_cv"] == ["Python", "Docker"]
    assert cov["in_letter"] == ["Power BI"]
    assert cov["missed_but_in_master"] == [
        "Kubernetes"
    ]  # you have it, text leaves it out
    assert cov["true_gaps"] == ["Terraform"]  # not in your CV at all
    assert cov["cv_pct"] == 40 and cov["letter_pct"] == 20 and cov["combined_pct"] == 60


def test_no_terms_means_no_percentage_not_100():
    cov = kc.coverage([], cv_text="x", letter_text="y", master_text="z")
    assert cov["total"] == 0 and cov["combined_pct"] is None


def test_content_text_helpers_cover_every_field():
    from services.apply_pack import (
        ApplyPackContent,
        CoverLetterParts,
        SelectedProject,
        SelectedSkillGroup,
        TailoredBullet,
        TailoredRole,
    )

    c = ApplyPackContent(
        ats_alignment_pct=0,
        ats_keywords_matched=[],
        ats_keywords_missing=[],
        tailored_summary="Backend engineer",
        tailored_experience=[
            TailoredRole(
                company="Acme",
                bullets=[
                    TailoredBullet(text="Cut latency with Redis", has_real_metric=False)
                ],
            )
        ],
        cover_letter=CoverLetterParts(
            strongest_match="Strong in Python",
            concrete_example="Shipped Kafka pipeline",
            gaps_named=["Terraform is new to me"],
            close="Happy to talk about the billing platform",
        ),
        selected_projects=[
            SelectedProject(name="Shop", bullets=["Stripe checkout in Flask"])
        ],
        selected_skills=[
            SelectedSkillGroup(category="Languages", items=["Go", "Rust"])
        ],
    )
    cv = kc.cv_text_of(c)
    assert all(w in cv for w in ("Backend engineer", "Redis", "Stripe", "Rust"))
    assert "Python" not in cv  # the letter is separate
    letter = kc.letter_text_of(c)
    assert all(w in letter for w in ("Python", "Kafka", "billing platform"))
    assert "Terraform" not in letter  # the private gaps list is not letter text


def test_admitting_a_gap_in_the_letter_does_not_count_as_having_the_skill():
    cov = kc.coverage(
        ["Terraform", "Docker"],
        cv_text="Used Docker daily",
        letter_text="I have not used Terraform in production yet",
        master_text="Docker Python",
    )
    assert cov["in_letter"] == [] and cov["true_gaps"] == ["Terraform"]
    assert cov["combined_pct"] == 50


# ── end to end through the apply pack stream ─────────────────────────────────
@pytest.mark.anyio
async def test_stream_reports_measured_coverage_and_restores_dropped_skill(monkeypatch):
    import services.apply_pack as ap
    from services.ai_models import ModelFallbackLLM, PickedModel
    from services.apply_pack_graph import _HumanizerPass
    from tests.conftest import FakeStructuredLLM

    draft = ap.ApplyPackDraft(
        tailored_summary="Backend developer shipping FastAPI services.",
        tailored_experience=[
            ap.TailoredRole(
                company="Fictional Labs",
                bullets=[
                    ap.TailoredBullet(
                        text="Built FastAPI services for billing", has_real_metric=False
                    )
                ],
            )
        ],
        cover_letter=ap.CoverLetterParts(
            strongest_match="I build FastAPI services.",
            concrete_example="At Fictional Labs I shipped billing APIs.",
            gaps_named=["I have not used Kubernetes in production yet."],
            close="I would like to help scale your platform.",
        ),
        selected_projects=[],
        selected_skills=[ap.SelectedSkillGroup(category="Backend", items=["FastAPI"])],
    )
    critique = ap.ATSCritique(
        ats_alignment_pct=99,  # the model's flattering guess
        ats_keywords_matched=["FastAPI", "PostgreSQL"],
        ats_keywords_missing=["Kubernetes"],
        issues=[],
    )
    humanized = _HumanizerPass(
        tailored_summary=draft.tailored_summary,
        tailored_experience=draft.tailored_experience,
        cover_letter=draft.cover_letter,
    )
    # PostgreSQL is in your CV but not in the draft: that triggers the one revise pass.
    revision = ap.ApplyPackRevision(**draft.model_dump(), ats_fixes=[])
    fake = FakeStructuredLLM([draft, critique, revision, humanized, None])

    async def pick(user, purpose, make):
        return PickedModel(ModelFallbackLLM(fake, None, "apply_pack"), "fake", "fake")

    async def brief(*a, **k):
        return "brief"

    monkeypatch.setattr(ap, "pick_llm", pick)
    monkeypatch.setattr(ap, "generate_job_brief", brief)
    # One revise pass and no re-check: the fake queue holds exactly that conversation.
    monkeypatch.setattr("config.settings.apply_pack_max_revise_rounds", 1)
    user = {
        "_id": "u1",
        "cv": {
            "structured": {
                "name": "Riley",
                "experience": [
                    {
                        "company": "Fictional Labs",
                        "title": "Dev",
                        "bullets": ["Built FastAPI services"],
                    }
                ],
                "projects": [],
                "skills": [{"category": "Backend", "items": ["FastAPI", "PostgreSQL"]}],
            }
        },
    }
    job = {
        "_id": "j1",
        "title": "Backend Engineer",
        "company": "Acme",
        "full_text": "Python FastAPI PostgreSQL Kubernetes " * 20,
    }
    done = None
    async for kind, data in ap.generate_apply_pack_stream(
        job, user, {"score": 8, "matched_strengths": []}
    ):
        if kind == "done":
            done = data
    cov = done["ats"]["coverage"]
    # PostgreSQL was dropped from the skills list but is in your CV: put back, so it counts
    assert "PostgreSQL" in cov["in_cv"]
    assert cov["true_gaps"] == ["Kubernetes"]
    assert cov["combined_pct"] == 67 and done["ats"]["alignment_pct"] == 67
    assert (
        cov["estimated_pct"] == 99
    )  # model guess kept for comparison, never shown as the result
    assert cov["draft_pct"] is not None
    assert "KEYWORD COVERAGE: 67%" in done["pack"]
    # Each stage is measured, so a coverage drop can be pinned on the stage that caused it.
    stages = [t["stage"] for t in cov["trace"]]
    assert stages[:3] == ["first_draft", "after_revise", "after_humanize"]
    assert stages[-1] == "final" and cov["trace"][-1]["pct"] == cov["combined_pct"]


# ── alternatives: "MongoDB or PostgreSQL", "React/Vue" ───────────────────────
def test_compound_terms_split_into_separate_keywords():
    assert kc.normalize_terms(["MongoDB or PostgreSQL"]) == ["MongoDB", "PostgreSQL"]
    assert kc.normalize_terms(["React/Vue"]) == ["React", "Vue"]
    assert kc.normalize_terms(["Kafka and/or RabbitMQ"]) == ["Kafka", "RabbitMQ"]


def test_fixed_names_with_a_slash_stay_whole():
    assert kc.normalize_terms(["CI/CD", "A/B", "TCP/IP", "I/O"]) == [
        "CI/CD",
        "A/B",
        "TCP/IP",
        "I/O",
    ]
    assert kc.alt_groups(["CI/CD", "Docker"]) == []


def test_one_alternative_in_the_cv_covers_the_pair():
    raw = ["MongoDB or PostgreSQL", "Docker"]
    terms = kc.normalize_terms(raw)
    cov = kc.coverage(
        terms,
        cv_text="Built APIs on MongoDB. Docker daily.",
        letter_text="",
        master_text="MongoDB, Docker",
        groups=kc.alt_groups(raw),
    )
    assert cov["combined_pct"] == 100 and cov["true_gaps"] == []
    matched, missing = kc.split_by_text(terms, cov)
    assert (
        matched == ["MongoDB", "Docker"] and missing == []
    )  # PostgreSQL is not "missing"


def test_without_the_group_the_unused_alternative_would_count_missing():
    terms = kc.normalize_terms(["MongoDB or PostgreSQL"])
    cov = kc.coverage(terms, cv_text="MongoDB", letter_text="", master_text="MongoDB")
    assert cov["combined_pct"] == 50  # why groups= exists


def test_neither_alternative_is_two_real_gaps():
    raw = ["MongoDB or PostgreSQL"]
    cov = kc.coverage(
        kc.normalize_terms(raw),
        cv_text="Excel",
        letter_text="",
        master_text="Excel",
        groups=kc.alt_groups(raw),
    )
    assert cov["true_gaps"] == ["MongoDB", "PostgreSQL"]


def test_alternative_in_master_but_not_shipped_is_flagged_for_a_fix():
    raw = ["MongoDB or PostgreSQL"]
    cov = kc.coverage(
        kc.normalize_terms(raw),
        cv_text="Python",
        letter_text="",
        master_text="Python, PostgreSQL",
        groups=kc.alt_groups(raw),
    )
    assert cov["missed_but_in_master"] == ["PostgreSQL"] and cov["true_gaps"] == []
