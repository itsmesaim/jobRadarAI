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
