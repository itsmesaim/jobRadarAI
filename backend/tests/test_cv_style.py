"""Default CV template ("slate"): header, sections, entries, ATS-safe output."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

import services.apply_pack as ap
from services import cv_latex_boilerplate as bp
from tests.fixtures.pack_cases import backend_case

FULL = {
    "name": "Riley Quinn",
    "email": "riley@example.com",
    "phone": "+353 1 000 0000",
    "location": "Dublin, Ireland",
    "links": {
        "website": "https://riley.example.com",
        "linkedin": "https://linkedin.com/in/riley-quinn",
        "github": "https://github.com/rileyq",
    },
    "summary": "Backend developer.",
    "experience": [
        {
            "title": "Developer",
            "company": "Fictional Labs",
            "start": "2022",
            "end": "Present",
            "bullets": ["Built billing", "Wrote tests"],
        },
        {
            "company": "Northwind Systems",
            "start": "2020",
            "end": "2022",
            "bullets": ["Maintained ETL"],
        },
    ],
    "projects": [
        {
            "name": "Shop",
            "live_url": "https://shop.example.com",
            "repo_url": "https://github.com/rileyq/shop",
            "bullets": ["Stripe checkout"],
        }
    ],
    "education": [
        {
            "degree": "BSc Computing",
            "institution": "Sample University",
            "start": "2016",
            "end": "2020",
        }
    ],
    "skills": [
        {"category": "Backend", "items": ["Python", "FastAPI"]},
        {"category": "Tools", "items": ["Docker", "pytest"]},
    ],
}


def _user(structured=None, **extra):
    return {
        "name": "Riley Quinn",
        "cv": {"structured": structured if structured is not None else FULL},
        **extra,
    }


def _tex(user):
    return bp.personalize_boilerplate(user)


def _bare_pipes(tex):
    return [l for l in tex.splitlines() if "|" in l.replace("\\textbar", "")]


# ── template source ──────────────────────────────────────────────────────────
def test_slate_is_the_default_and_has_the_style_basics():
    tex = _tex(_user())
    assert "a4paper" in tex and "Latin Modern Sans" in tex and "2C4A5E" in tex
    assert r"\renewcommand{\labelitemi}{\tiny\textbullet}" in tex
    assert "\\color{accent}" in tex and "\\titlerule" in tex


@pytest.mark.parametrize("preset", ["slate", "classic", "compact", "technical"])
def test_no_bare_pipe_or_em_dash_in_any_preset(preset):
    tex = _tex(_user(cv_template_preset=preset))
    assert _bare_pipes(tex) == [] and "\u2014" not in tex


def test_template_constant_itself_has_no_bare_pipe_or_em_dash():
    for name in ("CV_LATEX_BOILERPLATE", "CV_LATEX_SLATE"):
        src = getattr(bp, name)
        assert "|" not in src.replace("\\textbar", "") and "\u2014" not in src


def test_other_presets_keep_their_old_look():
    tex = _tex(_user(cv_template_preset="classic"))
    assert "Latin Modern Roman" in tex and "2C4A5E" not in tex


def test_unknown_preset_falls_back_to_slate():
    assert "2C4A5E" in _tex(_user(cv_template_preset="nonsense"))


def test_custom_template_still_wins():
    custom = (
        Path(__file__).parent.parent / "data" / "cv_templates" / "sample.tex"
    ).read_text()
    tex = _tex(_user(cv_latex_template=custom))
    assert "2C4A5E" not in tex


# ── header ───────────────────────────────────────────────────────────────────
def test_header_is_left_aligned_with_two_info_lines_in_order():
    tex = _tex(_user(visa_country="Ireland", visa_type="Stamp 1G"))
    head = tex.split(r"\begin{document}")[1].split(r"\section")[0]
    assert "center" not in head
    l1 = next(l for l in head.splitlines() if "Dublin" in l)
    l2 = next(l for l in head.splitlines() if "linkedin" in l.lower() and "href" in l)
    assert l1.index("Dublin") < l1.index("+353") < l1.index("riley@example.com")
    assert (
        l2.index("riley.example.com")
        < l2.index("LinkedIn")
        < l2.index("GitHub")
        < l2.index("Eligible to work in Ireland (Stamp 1G)")
    )


def test_every_header_link_is_a_real_href():
    head = _tex(_user()).split(r"\begin{document}")[1].split(r"\section")[0]
    assert head.count(r"\href{") == 4  # email, site, LinkedIn, GitHub


@pytest.mark.parametrize(
    "keep",
    [
        {"name": "A"},
        {"name": "A", "email": "a@x.com"},
        {"name": "A", "phone": "1", "location": "Cork"},
        {"name": "A", "links": {"github": "https://github.com/a"}},
        {
            "name": "A",
            "email": "a@x.com",
            "links": {
                "website": "https://a.com",
                "linkedin": "https://linkedin.com/in/a",
            },
        },
    ],
)
def test_missing_profile_fields_leave_no_stray_separators(keep):
    tex = _tex(_user(keep))
    head = tex.split(r"\begin{document}")[1].split(r"\section")[0].replace("\n", " ")
    seps = head.count(r"\textbar")
    items = len([m for m in keep if m in ("email", "phone", "location")]) + len(
        [v for v in (keep.get("links") or {}).values() if v]
    )
    assert seps <= max(items - 1, 0) and not re.search(
        r"\\textbar\{\}\s*(\\textbar|\}|$)", head
    )
    assert not re.search(r"(^|\{)\s*\\textbar", head)


def test_empty_profile_has_no_empty_header_lines():
    tex = _tex(_user({"name": "A"}))
    head = tex.split(r"\begin{document}")[1].split(r"\section")[0]
    assert "\\textbar" not in head and "\\\\[2pt]\n  \\\\" not in head


# ── sections and entries ─────────────────────────────────────────────────────
def test_section_titles_are_title_case():
    tex = _tex(_user())
    titles = re.findall(r"\\section\{([^}]*)\}", tex)
    assert titles and all(t == t.title() and t != t.upper() for t in titles)


def test_skills_are_paragraphs_not_bullets_or_line_breaks():
    tex = _tex(_user())
    block = tex.split(r"\section{Technical Skills}")[1].split(r"\section")[0]
    assert r"\begin{itemize}" not in block and r"\\" not in block
    assert r"\textbf{Backend:} Python, FastAPI" in block and "\n\n" in block.strip()


def test_experience_entry_shape_and_untitled_role():
    tex = _tex(_user())
    assert (
        r"\textbf{Developer} \hfill 2022--Present\\" in tex
        and r"\textit{Fictional Labs}" in tex
    )
    assert (
        r"\textbf{Northwind Systems} \hfill 2020--2022" in tex
    )  # no title: company leads, no "Role"
    assert "Role" not in tex and "None" not in tex


def test_project_entry_has_italic_links_line():
    tex = _tex(_user())
    assert (
        r"\textbf{Shop}" in tex
        and r"\textit{" in tex.split(r"\textbf{Shop}")[1].split(r"\begin{itemize}")[0]
    )


def test_dates_use_en_dash_syntax():
    tex = _tex(_user())
    assert "2022--Present" in tex and "2016--2020" in tex and "\u2013" not in tex


def test_tailored_pack_uses_the_same_style():
    case = backend_case()
    user = _user({"name": "Riley Quinn", **case["structured"]})
    tex, dropped = bp.assemble_tailored_tex(
        user, {"title": "Dev", "company": "Acme"}, case["content"]
    )
    assert "2C4A5E" in tex and dropped == [] and _bare_pipes(tex) == []


# ── real compile (the app's own tectonic) ────────────────────────────────────
BIN = Path(bp.__file__).resolve().parent.parent / "bin" / "tectonic"
needs_engine = pytest.mark.skipif(
    not BIN.exists(), reason="backend/bin/tectonic not installed"
)


@pytest.fixture(scope="module")
def compiled(tmp_path_factory):
    from services.pdf_compile import compile_tex_to_pdf

    pdf, pages = compile_tex_to_pdf(
        _tex(_user(visa_country="Ireland", visa_type="Stamp 1G"))
    )
    path = tmp_path_factory.mktemp("pdf") / "cv.pdf"
    path.write_bytes(pdf)
    return path, pages


@needs_engine
def test_compiles_to_one_a4_page_with_lm_sans_and_clean_text(compiled):
    path, pages = compiled
    assert pages == 1
    fonts = subprocess.run(
        ["pdffonts", str(path)], capture_output=True, text=True
    ).stdout
    assert "LMSans" in fonts and "LMRoman" not in fonts
    info = subprocess.run(["pdfinfo", str(path)], capture_output=True, text=True).stdout
    assert "595.28 x 841.89" in info
    text = subprocess.run(
        ["pdftotext", "-layout", str(path), "-"], capture_output=True, text=True
    ).stdout
    assert (
        "\u2014" not in text
        and "Riley Quinn" in text
        and "Dublin, Ireland | +353 1 000 0000 | riley@example.com" in text
    )
    assert re.search(r"2022\u20132022|2022.2?Present", text) or "Present" in text
    assert not re.search(
        r"\u2013", re.sub(r"\d{4}\s*\u2013\s*(\d{4}|Present)", "", text)
    )


@pytest.mark.parametrize(
    "start,end,expected",
    [
        ("2020", "2022", " \\hfill 2020--2022"),
        ("2020", None, " \\hfill 2020--Present"),
        ("Jan 2020", "", " \\hfill Jan 2020--Present"),
        (None, None, ""),
        ("", "", ""),
        ("None", "None", ""),
        ("null", "N/A", ""),
        (None, "2021", " \\hfill 2021"),
        ("None", "2021", " \\hfill 2021"),
        ("2019", "null", " \\hfill 2019--Present"),
    ],
)
def test_dates_never_print_none_dashes_or_a_fake_present(start, end, expected):
    assert bp._date_range_line(start, end) == expected


def test_empty_sections_are_dropped_from_the_pdf_source():
    tex = "\\section{Key Projects}\n\n% nothing\n\\section{Education}\nBSc\n\\section{Skills}\n  \n\\end{document}"
    out = bp._drop_empty_sections(tex)
    assert (
        "Key Projects" not in out
        and "Education" in out
        and "\\section{Skills}" not in out
    )
