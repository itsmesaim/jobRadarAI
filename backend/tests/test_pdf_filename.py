"""Download names: never the literal word Company, no fake parts."""

import pytest

from services.cv_latex_boilerplate import suggested_pdf_filename, suggested_tex_filename

USER = {"cv": {"structured": {"name": "Riley Quinn"}}}


def test_full_names_keep_the_old_pattern():
    job = {"company": "Northwind Billing", "title": "Backend Developer"}
    assert (
        suggested_pdf_filename(USER, job)
        == "Riley_Quinn_Northwind_Billing_Backend_Developer.pdf"
    )
    assert (
        suggested_pdf_filename(USER, job, suffix="cover_letter")
        == "Riley_Quinn_Northwind_Billing_Backend_Developer_cover_letter.pdf"
    )
    assert suggested_tex_filename(USER, job).endswith("_Backend_Developer.tex")


@pytest.mark.parametrize("company", [None, "", "   ", "Company", "company", "Unknown"])
def test_missing_company_is_left_out_and_never_spelled_company(company):
    job = {"company": company, "title": "Backend Developer"}
    cover = suggested_pdf_filename(USER, job, suffix="cover_letter")
    assert cover == "Riley_Quinn_Backend_Developer_CoverLetter.pdf"
    assert "company" not in cover.lower()
    cv = suggested_pdf_filename(USER, job)
    assert cv == "Riley_Quinn_Backend_Developer.pdf"
    assert "company" not in suggested_tex_filename(USER, job).lower()


def test_missing_title_is_left_out_too():
    name = suggested_pdf_filename(USER, {"company": "Acme", "title": ""})
    assert name == "Riley_Quinn_Acme.pdf" and "role" not in name.lower()


def test_nothing_known_still_gives_a_name():
    assert suggested_pdf_filename({}, {}) == "Candidate.pdf"
    assert (
        suggested_pdf_filename({}, {}, suffix="cover_letter")
        == "Candidate_CoverLetter.pdf"
    )
