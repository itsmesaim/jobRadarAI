# ruff: noqa: F811  (pytest fixtures imported from other test files)
"""#15, #17, #21: the whole job post reaches the pack, and the CV's languages,
certifications and degree specialization reach the rating, the brief and the PDF."""

import fitz
import pytest
from bson import ObjectId

from services import apply_pack as ap
from services import rating
from services.cv_latex_boilerplate import (
    compile_apply_pack_cv_pdf,
    format_boilerplate_section,
)
from tests.conftest import needs_tectonic
from tests.redteam_fake import PROMPTS, Fake
from tests.test_rating import USER, _job, _rating, llm  # noqa: F401

MUST = "Requirements (must have): Kubernetes, Terraform and German C1."
# A long intro first, as real posts have. The requirements start after 6,000 characters.
LONG_JD = (
    "We are a friendly company that builds payment software for shops. " * 95 + MUST
)

CV = {
    **USER["cv"]["structured"],
    "languages": ["English (native)", "German (C1)"],
    "certifications": ["AWS Certified Solutions Architect \u2013 Associate", "CKA #42"],
    "education": [
        {
            "degree": "BSc Computer Science",
            "institution": "Maynooth University",
            "start": "2019",
            "end": "2023",
            "specialization": "Minor (Honours) in AI & ML in Healthcare",
        }
    ],
}
ME = {"name": "Riley", "cv": {"structured": CV}}
FACTS = ("German (C1)", "AWS Certified Solutions Architect", "Minor (Honours) in AI")
PARSED = ap.ApplyPackContent(
    ats_alignment_pct=70,
    ats_keywords_matched=[],
    ats_keywords_missing=[],
    tailored_summary="Python developer.",
    tailored_experience=[],
    cover_letter=ap.CoverLetterParts(
        strongest_match="I build APIs.",
        concrete_example="",
        gaps_named=[],
        close="",
    ),
)


@pytest.mark.anyio
async def test_the_pack_sees_the_requirements_at_the_end_of_a_long_post(
    mongo_db, monkeypatch
):
    async def pick(*a, **k):
        from types import SimpleNamespace

        return SimpleNamespace(llm=Fake(), provider="openai", model="fake")

    monkeypatch.setattr(ap, "pick_llm", pick)
    PROMPTS.clear()
    job = {
        "_id": "j1",
        "title": "Platform Engineer",
        "company": "Globex",
        "full_text": LONG_JD,
    }
    try:
        async for _ in ap.generate_apply_pack_stream(
            job, {"_id": ObjectId(), **ME}, {"score": 8, "gaps": []}
        ):
            pass
    except Exception:
        pass  # the fake writes no pack; what was asked is what is checked
    assert len(LONG_JD) > 6000 and PROMPTS
    assert any(MUST in human for _, human in PROMPTS), "no prompt had the requirements"


def test_the_claim_check_and_the_brief_see_them_too():
    from services.claim_check import fact_sheet

    assert any(MUST in f for f in fact_sheet(ME, {"full_text": LONG_JD}).values())


@pytest.mark.anyio
async def test_the_brief_has_the_whole_post_and_the_whole_cv():
    brief = await rating.generate_job_brief(
        {**_job(), "full_text": LONG_JD}, ME, {"score": 8}
    )
    for text in (MUST, *FACTS, "CKA #42"):
        assert text in brief, text


@pytest.mark.anyio
async def test_the_rating_prompt_has_languages_and_certifications(llm):
    llm.responses = [_rating()]
    await rating.rate_job_for_user(_job(), ME)
    prompt = llm.prompt_text()
    for text in ("German (C1)", "AWS Certified Solutions Architect", "CKA #42"):
        assert text in prompt, text


@needs_tectonic
@pytest.mark.parametrize("preset", ["slate", "classic", "technical"])
def test_the_pdf_prints_languages_certifications_and_specialization(preset):
    user = {**ME, "cv_template_preset": preset}
    pdf, overflow, _, warns = compile_apply_pack_cv_pdf(user, _job(), PARSED)
    text = " ".join(
        " ".join(p.get_text() for p in fitz.open(stream=pdf, filetype="pdf")).split()
    )
    for wanted in (*FACTS, "English (native)", "CKA #42", "Healthcare"):
        assert wanted in text, (preset, wanted, text)
    assert "Certifications" in text and "Languages" in text and not warns


def test_a_cv_without_them_gets_no_empty_headings():
    bare = {"name": "Riley", "cv": {"structured": USER["cv"]["structured"]}}
    tex = format_boilerplate_section(bare, _job())
    assert "Certifications" not in tex and "{Languages}" not in tex


def test_an_order_saved_before_still_gets_the_new_sections_and_they_can_be_hidden():
    saved = {"order": ["education", "experience", "summary", "skills", "projects"]}
    tex = format_boilerplate_section({**ME, "cv_sections": saved}, _job())
    assert "German (C1)" in tex and "CKA" in tex
    hidden = {**saved, "languages": False}
    tex = format_boilerplate_section({**ME, "cv_sections": hidden}, _job())
    assert "German (C1)" not in tex and "CKA" in tex


@needs_tectonic
def test_a_custom_template_without_room_for_them_says_so():
    custom = (
        "\\documentclass{article}\n\\begin{document}\nNAME_PLACEHOLDER\n\n"
        "{{{SUMMARY_PLACEHOLDER}}}\n{{{EXPERIENCE_PLACEHOLDER}}}\n\\end{document}"
    )
    user = {**ME, "cv_latex_template": custom}
    *_, warns = compile_apply_pack_cv_pdf(user, _job(), PARSED)
    assert "extras_not_in_template" in warns
