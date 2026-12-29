"""CV output and input fixes: empty header lines, hidden Word text, a refused custom
template, page download caps and the environment given to external tools."""

import io
import os
import subprocess

import httpx
import pytest
from docx import Document
from docx.enum.text import WD_COLOR_INDEX
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor
import fitz

from routes import users as users_routes
from scripts import warm_tex_cache
from services import apply_pack_backstops as backstops
from services import cv_latex_boilerplate as latex
from services import job_age, jooble_crawler, pdf_compile
from services.cv_parser import extract_text_from_docx
from tests.conftest import needs_tectonic

SECRET = "sk-must-not-leak"
NO_CONTACT = {"cv": {"structured": {"name": "Riley", "experience": [{"company": "C"}]}}}
PRESETS = ["slate", "classic", "compact", "technical"]
WHITE, NAVY = RGBColor(0xFF, 0xFF, 0xFF), "1F2A44"


# ── no contact details ──────────────────────────────────────────────────────


@pytest.mark.parametrize("preset", PRESETS)
def test_empty_header_lines_leave_no_bare_line_break(preset):
    tex = latex.personalize_boilerplate(
        {**NO_CONTACT, "cv_template_preset": preset}, job={}
    )
    header = tex.split("\\begin{document}")[1]
    assert not any(x.strip().startswith("\\\\") for x in header.splitlines())
    assert "\\begin{itemize}\n\n\\end{itemize}" not in tex


@needs_tectonic
@pytest.mark.parametrize("preset", PRESETS)
def test_cv_without_contact_details_compiles(preset):
    tex = latex.personalize_boilerplate(
        {**NO_CONTACT, "cv_template_preset": preset}, job={}
    )
    assert pdf_compile.compile_tex_to_pdf(tex)[0].startswith(b"%PDF")


# ── hidden text in Word files ───────────────────────────────────────────────


def _docx(build) -> str:
    doc = Document()
    doc.add_paragraph("Riley, Python developer")
    build(doc)
    out = io.BytesIO()
    doc.save(out)
    return extract_text_from_docx(out.getvalue())


def _run(doc, text, **font):
    run = doc.add_paragraph("seen ").add_run(text)
    for name, value in font.items():
        if name == "color":
            run.font.color.rgb = value
        else:
            setattr(run.font, name, value)


def _fill(cell, colour):
    shade = OxmlElement("w:shd")
    shade.set(qn("w:fill"), colour)
    cell._tc.get_or_add_tcPr().append(shade)


@pytest.mark.parametrize(
    "font",
    [
        {"color": WHITE},
        {"color": RGBColor(0xFA, 0xFA, 0xFA)},
        {"hidden": True},
        {"size": Pt(1)},
    ],
)
def test_hidden_word_text_is_removed(font):
    text = _docx(lambda d: _run(d, "SECRETSKILL", **font))
    assert "SECRETSKILL" not in text and "Riley" in text and "seen" in text


def test_text_hidden_by_its_style_is_removed():
    def build(doc):
        doc.styles.add_style("Ghost", 1).font.color.rgb = WHITE
        doc.add_paragraph("SECRETSKILL", style="Ghost")

    assert "SECRETSKILL" not in _docx(build)


def test_visible_light_text_is_kept():
    def build(doc):
        cell = doc.add_table(rows=1, cols=1).rows[0].cells[0]
        _fill(cell, NAVY)
        cell.paragraphs[0].add_run("SIDEBAR").font.color.rgb = WHITE
        _run(doc, "HIGHLIGHTED", color=WHITE, highlight_color=WD_COLOR_INDEX.BLACK)
        _run(doc, "GREYTEXT", color=RGBColor(0x88, 0x88, 0x88))
        styled = doc.add_table(rows=1, cols=1, style="Light Shading Accent 1")
        styled.rows[0].cells[0].paragraphs[0].add_run(
            "TABLEHEAD"
        ).font.color.rgb = WHITE

    text = _docx(build)
    for word in ("SIDEBAR", "HIGHLIGHTED", "GREYTEXT", "TABLEHEAD"):
        assert word in text


# ── a saved template that is now refused ────────────────────────────────────

BAD_TEMPLATE = {
    "cv_latex_template": "\\documentclass{article}\\begin{document}"
    "NAME_PLACEHOLDER {{{SUMMARY_PLACEHOLDER}}} {{{EXPERIENCE_PLACEHOLDER}}}"
    "\\input{/etc/passwd}\\end{document}"
}


@pytest.mark.anyio
async def test_settings_says_why_the_template_is_not_used():
    out = await users_routes.get_cv_latex_template(user=BAD_TEMPLATE)
    assert "disallowed TeX command" in out["error"]
    assert (await users_routes.get_cv_latex_template(user={}))["error"] is None


def test_the_download_warns_that_the_template_was_skipped(monkeypatch):
    monkeypatch.setattr(pdf_compile, "compile_tex_to_pdf", lambda tex: (b"%PDF", 1))
    monkeypatch.setattr(backstops, "check_pdf_bytes", lambda *a, **k: [])
    monkeypatch.setattr(latex, "assemble_tailored_tex", lambda *a: ("", []))
    warns = latex.compile_apply_pack_cv_pdf(BAD_TEMPLATE, {}, None)[3]
    assert "custom_template_skipped" in warns
    assert "custom_template_skipped" in backstops.PDF_WARN_CODES
    assert (
        "custom_template_skipped"
        not in latex.compile_apply_pack_cv_pdf({}, {}, None)[3]
    )


# ── page download caps ──────────────────────────────────────────────────────

URL = "http://93.184.216.34/job"


class Endless(httpx.AsyncByteStream):
    """A page far bigger than any cap; counts what is actually read."""

    def __init__(self, start: bytes):
        self.start, self.sent = start, 0

    async def __aiter__(self):
        yield self.start
        for _ in range(2000):
            self.sent += 10_000
            yield b"<p>filler words</p>" * 527


def _client(body):
    return httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, stream=body))
    )


@pytest.mark.anyio
async def test_listing_check_stops_reading_and_still_finds_the_marker():
    body = Endless(b"<p>" + b"x " * 90_000 + b"This job is closed</p>")
    async with _client(body) as client:
        assert await job_age.check_listing(URL, client=client) == "closed"
    assert body.sent < 800_000


@pytest.mark.anyio
async def test_crawler_stops_reading_and_keeps_the_job_text():
    body = Endless(b"<p>Python developer wanted in Dublin.</p>")
    async with _client(body) as client:
        text = await jooble_crawler._fetch_full_text(client, URL)
    assert text.startswith("Python developer wanted in Dublin.") and len(text) > 5000
    assert body.sent < 100_000


# ── external tools get no secrets ───────────────────────────────────────────


@pytest.fixture
def runs(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", SECRET)
    monkeypatch.setenv("JWT_SECRET", SECRET)
    seen = []

    def fake(cmd, **kwargs):
        seen.append(kwargs.get("env"))
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake)
    return seen


def test_poppler_tools_get_a_minimal_environment(runs, monkeypatch):
    monkeypatch.setattr(backstops.shutil, "which", lambda name: f"/usr/bin/{name}")
    backstops.check_pdf_bytes(b"%PDF", page_count=1)
    assert len(runs) >= 2 and all(set(env) == {"PATH"} for env in runs)


def test_warm_tex_cache_gets_a_minimal_environment(runs, monkeypatch, tmp_path):
    binary = tmp_path / "tectonic"
    binary.write_text("")
    monkeypatch.setattr(pdf_compile, "TECTONIC_BIN", binary)
    monkeypatch.setattr(pdf_compile, "TECTONIC_CACHE_DIR", tmp_path / "cache")
    warm_tex_cache.main()
    assert runs and all(SECRET not in env.values() for env in runs)
    assert runs[0]["HOME"] == os.environ["HOME"] and "TECTONIC_CACHE_DIR" in runs[0]


# AUDIT #13: header, text box, nested table and content control text was lost,
# tables moved to the end, and a merged cell was repeated.
def test_word_text_keeps_every_part_in_its_place():
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls

    def build(doc):
        doc.sections[0].header.paragraphs[0].text = "Riley Doe riley@example.com"
        doc.add_paragraph("Experience")
        table = doc.add_table(rows=2, cols=2)
        table.cell(0, 0).text = "Engineer, Northwind, 2018 - 2022"
        table.cell(0, 1).text = "Built things at Northwind"
        table.cell(1, 0).merge(table.cell(1, 1)).text = "Merged once"
        table.cell(0, 1).add_table(rows=1, cols=1).cell(0, 0).text = "Nested degree"
        doc.add_paragraph("Education")
        sdt = parse_xml(
            f"<w:sdt {nsdecls('w')}><w:sdtContent><w:p><w:r><w:t>Control text</w:t>"
            "</w:r></w:p></w:sdtContent></w:sdt>"
        )
        box = parse_xml(
            f'<w:p {nsdecls("w")} xmlns:mc="http://schemas.openxmlformats.org/markup-'
            'compatibility/2006"><w:r><mc:AlternateContent><mc:Choice Requires="wps">'
            "<w:txbxContent><w:p><w:r><w:t>Skills in a box</w:t></w:r></w:p>"
            "</w:txbxContent></mc:Choice><mc:Fallback><w:txbxContent><w:p><w:r>"
            "<w:t>Skills in a box</w:t></w:r></w:p></w:txbxContent></mc:Fallback>"
            "</mc:AlternateContent></w:r></w:p>"
        )
        end = doc.element.body[-1]  # sectPr
        end.addprevious(sdt)
        end.addprevious(box)

    lines = _docx(build).split("\n")
    assert lines == [
        "Riley Doe riley@example.com",
        "Riley, Python developer",
        "Experience",
        "Engineer, Northwind, 2018 - 2022",
        "Built things at Northwind",
        "Nested degree",
        "Merged once",
        "Education",
        "Control text",
        "Skills in a box",
    ]


# AUDIT #25: a job with no company name disappeared from the CV.
def test_a_job_without_a_company_stays_on_the_cv():
    from types import SimpleNamespace

    from services import apply_pack as ap
    from services.cv_latex_boilerplate import assemble_tailored_tex

    job_entry = {"title": "Freelance Developer", "bullets": ["Built sites"]}
    user = {"cv": {"structured": {"experience": [job_entry]}}}
    roles = ap._one_entry_per_job([], [job_entry])
    assert [r.title for r in roles] == ["Freelance Developer"]
    parsed = SimpleNamespace(
        tailored_experience=roles,
        tailored_summary="s",
        selected_projects=[],
        selected_skills=[],
    )
    tex, dropped = assemble_tailored_tex(user, {"title": "Dev"}, parsed)
    assert not dropped
    assert "\\textbf{Freelance Developer}" in tex and "Built sites" in tex
    assert "\\textit{}" not in tex and "None" not in ap._format_master_cv(user)


# AUDIT #22: # or % in a project link broke the Slate template.
@needs_tectonic
@pytest.mark.parametrize("preset", ["slate", "classic"])
def test_project_link_with_hash_or_percent_compiles(preset):
    from services import pdf_compile
    from services.cv_latex_boilerplate import personalize_boilerplate

    user = {
        "cv_template_preset": preset,
        "cv": {
            "structured": {
                "name": "Riley",
                "projects": [
                    {
                        "name": "Tool",
                        "live_url": "https://example.com/a%20b#demo",
                        "bullets": ["Built it"],
                    }
                ],
            }
        },
    }
    pdf, _ = pdf_compile.compile_tex_to_pdf(personalize_boilerplate(user))
    with fitz.open(stream=pdf, filetype="pdf") as doc:
        links = [link.get("uri") for page in doc for link in page.get_links()]
    assert "https://example.com/a%20b#demo" in links


# AUDIT #23: scripts Latin Modern lacks printed as empty boxes.
@needs_tectonic
@pytest.mark.parametrize("preset", ["slate", "classic"])
def test_other_scripts_and_symbols_print(preset):
    from services import pdf_compile
    from services.cv_latex_boilerplate import personalize_boilerplate

    words = ["Иван Петров", "Ελληνικά", "₹12", "≥99", "✓", "東京開発", "서울"]
    user = {
        "cv_template_preset": preset,
        "cv": {"structured": {"name": words[0], "summary": " ".join(words)}},
    }
    pdf, _ = pdf_compile.compile_tex_to_pdf(personalize_boilerplate(user))
    with fitz.open(stream=pdf, filetype="pdf") as doc:
        text = "".join(page.get_text() for page in doc)
    for word in words:
        assert word in text, word


@needs_tectonic
def test_long_chinese_text_wraps():
    from services import pdf_compile

    tex = "\\documentclass{article}\\begin{document}" + "開" * 200 + "\\end{document}"
    pdf, _ = pdf_compile.compile_tex_to_pdf(tex)
    with fitz.open(stream=pdf, filetype="pdf") as doc:
        lines = [x for x in doc[0].get_text().split("\n") if "開" in x]
    assert len(lines) > 3 and sum(x.count("開") for x in lines) == 200


@needs_tectonic
def test_a_letter_no_font_has_stops_the_pdf_and_says_so():
    from services import pdf_compile

    tex = "\\documentclass{article}\\begin{document}Hello ᚠᚢ\\end{document}"
    with pytest.raises(pdf_compile.PdfCompileError, match="cannot print"):
        pdf_compile.compile_tex_to_pdf(tex)
