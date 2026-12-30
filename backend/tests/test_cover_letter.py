"""Cover letter v2: grounded 'why this job' line and a three-paragraph letter."""

import pytest

import services.apply_pack as ap
from services import cover_letter as cl_mod
from services import keyword_coverage as kc
from services.pack_quality import check_pack
from tests.fixtures.pack_cases import backend_case


def _cl(**kw):
    base = dict(
        strongest_match="I build FastAPI services.",
        concrete_example="At Acme I cut a nightly run from 4 hours to 35 minutes.",
        gaps_named=[
            "I have not run Kubernetes in production.",
            "I have used Flask less than FastAPI.",
        ],
        why_this_job="Your invoicing platform handles corrections across several currencies, which is the part I enjoy most.",
        close="I would like to talk about how your team handles those corrections.",
    )
    base.update(kw)
    return ap.CoverLetterParts(**base)


def test_old_four_part_letter_still_loads():
    c = ap.CoverLetterParts(
        strongest_match="a", concrete_example="b", gaps_named=[], close="c"
    )
    assert c.why_this_job == ""


def test_two_paragraphs_in_reading_order():
    paras = cl_mod.paragraphs(_cl())
    assert len(paras) == 2
    assert paras[0].startswith("I build FastAPI") and "35 minutes" in paras[0]
    assert paras[1].startswith("Your invoicing") and paras[1].endswith("corrections.")
    assert not any(
        "Kubernetes" in p or "Flask" in p for p in paras
    )  # gaps stay private


def test_empty_parts_leave_no_empty_paragraph():
    paras = cl_mod.paragraphs(_cl(gaps_named=[], why_this_job=""))
    assert len(paras) == 2 and all(p.strip() for p in paras)


def test_plain_text_has_greeting_and_signoff():
    text = cl_mod.render(_cl(), name="Riley Quinn", company="Acme")
    assert text.startswith("Dear Hiring Team,") and text.rstrip().endswith(
        "Riley Quinn"
    )
    assert "Best regards," in text


def test_pdf_letter_and_pack_text_use_the_same_paragraphs():
    from services.cv_latex_boilerplate import assemble_cover_letter_tex

    case = backend_case()
    content = case["content"].model_copy(update={"cover_letter": _cl()})
    tex = assemble_cover_letter_tex(
        {"name": "Riley Quinn"}, {"title": "Dev", "company": "Acme"}, content
    )
    for p in cl_mod.paragraphs(content.cover_letter):
        assert p.split(".")[0][:30] in tex
    assert (
        ap.format_apply_pack(
            {"title": "Dev", "company": "Acme"}, {}, content, {}
        ).count("Your invoicing")
        == 1
    )


def test_why_this_job_counts_toward_letter_text():
    content = backend_case()["content"].model_copy(update={"cover_letter": _cl()})
    assert "several currencies" in kc.letter_text_of(content)


def test_hook_must_come_from_the_posting():
    case = backend_case()
    jd = "Backend Engineer. FastAPI, PostgreSQL. You will own invoicing and billing corrections."
    good = case["content"].model_copy(
        update={
            "cover_letter": case["content"].cover_letter.model_copy(
                update={
                    "why_this_job": "Owning invoicing and billing corrections end to end is the work I want to do next."
                }
            )
        }
    )
    bad = case["content"].model_copy(
        update={
            "cover_letter": case["content"].cover_letter.model_copy(
                update={
                    "why_this_job": "Your recent Series B and award-winning culture inspire me."
                }
            )
        }
    )
    run = lambda c: check_pack(
        c, master_text=case["master"], structured=case["structured"], jd_text=jd
    )
    assert run(good) == []
    assert any("not from the posting" in f for f in run(bad))


def test_slate_letter_matches_the_slate_cv_and_other_presets_keep_theirs():
    from services import cv_latex_boilerplate as bp

    content = type(
        "C",
        (),
        {
            "cover_letter": ap.CoverLetterParts(
                strongest_match="a", concrete_example="b", gaps_named=[], close="c"
            )
        },
    )()
    job = {"title": "Dev", "company": "Acme"}
    slate = bp.assemble_cover_letter_tex({"name": "Riley Quinn"}, job, content)
    classic = bp.assemble_cover_letter_tex(
        {"name": "Riley Quinn", "cv_template_preset": "classic"}, job, content
    )
    assert (
        "2C4A5E" in slate
        and "Latin Modern Sans" in slate
        and "2C4A5E" in bp.CV_LATEX_SLATE
    )
    assert "2C4A5E" not in classic and "Latin Modern Roman" in classic


# ── the letter never admits a gap; gaps are private notes shown only in the app ──
GAP_PHRASES = [
    "I have not used Kubernetes in production.",
    "I haven't worked with Terraform.",
    "I have no experience with Go.",
    "My experience with Flask is limited.",
    "Limited experience with AWS.",
    "I am new to GraphQL.",
    "I have yet to ship Rust.",
    "I am still learning Kafka.",
]


def test_gap_words_never_reach_the_letter_text():
    from services.pack_quality import gap_statements

    cl = _cl()  # gaps_named holds two admissions
    letter = cl_mod.render(cl, name="Riley Quinn")
    assert "Kubernetes" not in letter and "Flask" not in letter
    assert gap_statements(letter) == []
    pdf_and_pack = " ".join(cl_mod.paragraphs(cl))
    assert "have not" not in pdf_and_pack


def test_gaps_and_prep_returns_only_the_private_notes():
    cl = _cl(gaps_named=["Gap: Kubernetes. Prep: run kind locally.", "  ", ""])
    assert cl_mod.gaps_and_prep(cl) == ["Gap: Kubernetes. Prep: run kind locally."]
    assert cl_mod.gaps_and_prep(_cl(gaps_named=[])) == []


def test_pack_text_shows_gaps_in_a_separate_private_section():
    case = backend_case()
    content = case["content"].model_copy(
        update={
            "cover_letter": _cl(gaps_named=["Gap: Kubernetes. Prep: run kind locally."])
        }
    )
    text = ap.format_apply_pack({"title": "Dev", "company": "Acme"}, {}, content, {})
    letter, private = text.split("GAPS AND PREP")
    assert "Kubernetes" not in letter.split("COVER LETTER:")[1]
    assert "Kubernetes" in private and "not in the letter" in private


@pytest.mark.parametrize("phrase", GAP_PHRASES)
def test_a_gap_statement_in_the_letter_fails_the_quality_gate(phrase):
    case = backend_case()
    content = case["content"].model_copy(deep=True)
    content.cover_letter.close += " " + phrase
    fails = check_pack(
        content, master_text=case["master"], structured=case["structured"]
    )
    assert any(f.startswith("gap statement in letter") for f in fails)


def test_the_gate_removes_a_gap_sentence_but_keeps_the_private_note():
    from services.pack_fix import autofix

    case = backend_case()
    content = case["content"].model_copy(deep=True)
    content.cover_letter.concrete_example += " I have not run Kubernetes in production."
    kw = dict(master_text=case["master"], structured=case["structured"])
    fixed, applied = autofix(
        content,
        check_pack(content, **kw),
        master_cv=case["master"],
        structured=case["structured"],
    )
    assert "Kubernetes" not in fixed.cover_letter.concrete_example
    assert any("gap statement" in a for a in applied)
    assert fixed.cover_letter.gaps_named == content.cover_letter.gaps_named


def test_missing_the_private_note_for_a_real_gap_is_flagged():
    case = backend_case()
    content = case["content"].model_copy(deep=True)
    content.cover_letter.gaps_named = []
    fails = check_pack(
        content,
        master_text=case["master"],
        structured=case["structured"],
        jd_text="Backend Engineer. FastAPI, PostgreSQL, Kubernetes required.",
    )
    assert any("gaps and prep" in f for f in fails)


def test_the_prompt_forbids_gaps_in_the_letter():
    assert "NEVER MENTIONS" in ap.DRAFT_SYSTEM_PROMPT
    assert "private" in ap.DRAFT_SYSTEM_PROMPT.lower()


@pytest.mark.parametrize(
    "text, wanted",
    [
        ("I build web apps. It also lists", "I build web apps."),
        ("I build web apps. It also lists.", "I build web apps."),
        ("I build web apps. I would like to discuss how my", "I build web apps."),
        ("I build web apps. My work covers testing, and", "I build web apps."),
        ("I build web apps. My work covers:", "I build web apps."),
        ("I build web apps. My work covers testing and.", "I build web apps."),
        # Whole sentences stay; one that only lacks its full stop gets it.
        (
            "I would like to talk about your portal",
            "I would like to talk about your portal.",
        ),
        ("That is the work I am used to.", "That is the work I am used to."),
        ('They call it "the portal."', 'They call it "the portal."'),
        ("Can we talk?", "Can we talk?"),
        (
            "It also lists retrieval work as preferred.",
            "It also lists retrieval work as preferred.",
        ),
        ("", ""),
    ],
)
def test_no_letter_part_ends_with_an_unfinished_line(text, wanted):
    from services.pack_fix import tidy
    from tests.fixtures.pack_cases import junior_case

    assert cl_mod.finished(text) == wanted
    content = junior_case()["content"].model_copy(deep=True)
    content.cover_letter.close = text
    assert tidy(content).cover_letter.close == wanted
    # A pack saved earlier prints clean too.
    assert cl_mod.paragraphs(content.cover_letter)[-1].endswith(
        wanted or content.cover_letter.why_this_job
    )


def test_the_letter_names_the_company_from_the_post():
    from services.cv_latex_boilerplate import assemble_cover_letter_tex
    from tests.fixtures.pack_cases import junior_case

    job = {
        "title": "Developer",
        "company": "Newline",
        "full_text": "malomatia is a technology company. Join malomatia in Doha.",
    }
    tex = assemble_cover_letter_tex(
        {"name": "Riley Quinn"}, job, junior_case()["content"]
    )
    assert "Developer at malomatia" in tex and "Newline" not in tex
