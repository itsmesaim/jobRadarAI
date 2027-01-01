"""Untrusted input reaching LaTeX (file-read via Tectonic) and the URL fetcher (SSRF)."""

from pathlib import Path

import httpx
import pytest
from fastapi import HTTPException

from services import url_fetch
from services.cv_latex_boilerplate import (
    CV_LATEX_BOILERPLATE,
    _boilerplate_for_user,
    _latex_escape,
)
from services.latex_template_safe import sanitize_and_validate_latex
from services.pdf_compile import TECTONIC_BIN

BACKEND = Path(__file__).resolve().parent.parent
SAMPLE_TEX = (BACKEND / "data" / "cv_templates" / "sample.tex").read_text()


def _doc(body: str) -> str:
    return (
        "\\documentclass{article}\n\\begin{document}\nNAME_PLACEHOLDER\n"
        "{{{SUMMARY_PLACEHOLDER}}}\n{{{EXPERIENCE_PLACEHOLDER}}}\n"
        f"{body}\n\\end{{document}}\n"
    )


# ── uploaded template validator ─────────────────────────────────────────────


@pytest.mark.parametrize(
    "payload",
    [
        r"\input{/app/backend/.env}",
        r"\input /etc/passwd",
        r"\@input{/etc/passwd}",
        r"\InputIfFileExists{/etc/passwd}{}{}",
        r"\include{../../.env}",
        r"\includegraphics{/etc/x.png}",
        r"\lstinputlisting{/etc/passwd}",
        r"\verbatiminput{/etc/passwd}",
        r"\newread\f \openin\f=/etc/passwd \read\f to\x",
        r"\usepackage{/tmp/evil}",
        r"^^5cinput^^7b/etc/passwd^^7d",
        r"\csname input\endcsname{/etc/passwd}",
        r"\lowercase{\INPUT{/etc/passwd}}",
        r"\scantokens{\input{/etc/passwd}}",
        r"\XeTeXpdffile /etc/x.pdf",
        r"\immediate\write18{rm -rf /}",
        r"\directlua{os.execute('id')}",
        # verified to leak size/hash with Tectonic before the fix
        r"\filesize{\string/etc/passwd}",
        r"\mdfivesum file{\string/etc/passwd}",
        r"\filedump length 40{x}",
        r"\pdffilesize{x}",
        r"\CatchFileDef\x{secret}{}",
        r"\import{dir}{file}",
        r"\subimport{dir}{file}",
        r"\newread\f \readline\f to\x",
        r"\ExplSyntaxOn \file_get:nnN {x} {} \l_tmpa_tl",
        r"\ior_open:Nn \g_tmpa_ior {x}",
        r"\tl_set_from_file:Nnn \l_tmpa_tl {} {x}",
        r"\VerbatimInput{x}",
        r"\includepdf{x}",
        r"\def\p{\detokenize{/etc/passwd}}",
    ],
)
def test_template_file_read_and_shell_payloads_rejected(payload):
    with pytest.raises(ValueError, match="disallowed"):
        sanitize_and_validate_latex(_doc(payload))


def test_commented_out_payload_is_allowed():
    sanitize_and_validate_latex(_doc(r"% never \input{/etc/passwd}"))


def test_shipped_templates_still_pass():
    """No false positives on the sample users download and edit."""
    assert sanitize_and_validate_latex(SAMPLE_TEX)


def test_template_structure_and_size_checks():
    with pytest.raises(ValueError, match="documentclass"):
        sanitize_and_validate_latex("hello")
    with pytest.raises(ValueError, match="placeholders"):
        sanitize_and_validate_latex(
            "\\documentclass{a}\\begin{document}\\end{document}"
        )
    with pytest.raises(ValueError, match="too large"):
        sanitize_and_validate_latex(b"x" * 200_001)
    with pytest.raises(ValueError, match="UTF-8"):
        sanitize_and_validate_latex(b"\xff\xfe")


def test_stored_malicious_template_falls_back_to_builtin():
    user = {"cv_latex_template": _doc(r"\input{/etc/passwd}")}
    tex = _boilerplate_for_user(user)
    assert "/etc/passwd" not in tex
    assert tex.startswith(CV_LATEX_BOILERPLATE[:30])


# ── escaping of CV / LLM text placed into the PDF ───────────────────────────


@pytest.mark.parametrize(
    "text,expected",
    [
        ("50% & #1_fast {x}", r"50\% \& \#1\_fast \{x\}"),
        ("C:\\path", r"C:\textbackslash{}path"),  # braces of the macro not re-escaped
        ("$5 ~ x^2", r"\$5 \textasciitilde{} x\textasciicircum{}2"),
        ("", ""),
    ],
)
def test_latex_escape(text, expected):
    assert _latex_escape(text) == expected


def test_caret_escape_payload_is_neutralized():
    out = _latex_escape("^^5cinput^^7b/etc/passwd^^7d")
    assert "^" not in out.replace(r"\textasciicircum{}", "")


@pytest.mark.skipif(not TECTONIC_BIN.exists(), reason="Tectonic binary not installed")
def test_real_compile_does_not_leak_file(tmp_path):
    """End to end with the real engine: escaped CV text must not read a server file."""
    import fitz

    from services.pdf_compile import compile_tex_to_pdf

    canary = tmp_path / "canary.txt"
    canary.write_text("secret-canary-123")
    body = _latex_escape(f"Led team. ^^5cinput^^7b{canary}^^7d")
    pdf, _ = compile_tex_to_pdf(
        "\\documentclass{article}\\begin{document}" + body + "\\end{document}",
        timeout_s=180,
    )
    text = fitz.open(stream=pdf, filetype="pdf")[0].get_text()
    assert "secret-canary-123" not in text


# ── URL fetch SSRF guard ────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://example.com/x",
        "http://localhost:8000/admin",
        "http://api.localhost/",
        "http://printer.local/",
        "http://127.0.0.1/",
        "http://10.0.0.5/",
        "http://192.168.1.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://0.0.0.0/",
        "http:///nohost",
    ],
)
def test_ssrf_targets_rejected(url):
    with pytest.raises(HTTPException) as e:
        url_fetch.validate_fetch_url(url)
    assert e.value.status_code == 400


def test_public_url_allowed(monkeypatch):
    import ipaddress

    monkeypatch.setattr(
        url_fetch,
        "_resolve_host_ips",
        lambda h: [ipaddress.ip_address("93.184.216.34")],
    )
    assert url_fetch.validate_fetch_url(" https://jobs.example.com/1 ") == (
        "https://jobs.example.com/1"
    )


def test_html_text_extraction_skips_scripts_and_nav():
    p = url_fetch._TextExtractor()
    p.feed(
        "<html><title> Dev Job </title><nav>Menu</nav><script>evil()</script>"
        "<p>Build   APIs</p><footer>Cookies</footer></html>"
    )
    assert p.title == "Dev Job"
    assert p.text == "Build APIs"


def _patch_transport(monkeypatch, handler, public_hosts=("jobs.example.com",)):
    import ipaddress

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        url_fetch.httpx,
        "AsyncClient",
        lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw),
    )

    def resolve(host):
        ip = "93.184.216.34" if host in public_hosts else host
        return [ipaddress.ip_address(ip)]

    monkeypatch.setattr(url_fetch, "_resolve_host_ips", resolve)


@pytest.mark.anyio
async def test_fetch_happy_path(monkeypatch):
    body = "<title>Backend Dev</title><p>" + "We build Python APIs. " * 10 + "</p>"
    _patch_transport(monkeypatch, lambda req: httpx.Response(200, html=body))
    out = await url_fetch.fetch_job_page_text("https://jobs.example.com/1")
    assert out["title"] == "Backend Dev" and "Python APIs" in out["text"]


@pytest.mark.anyio
async def test_fetch_thin_page_is_422(monkeypatch):
    _patch_transport(monkeypatch, lambda req: httpx.Response(200, html="<p>hi</p>"))
    with pytest.raises(HTTPException) as e:
        await url_fetch.fetch_job_page_text("https://jobs.example.com/1")
    assert e.value.status_code == 422


@pytest.mark.anyio
async def test_redirect_to_internal_host_is_never_requested(monkeypatch):
    hits = []

    def handler(req):
        hits.append(req.url.host)
        if req.url.host == "jobs.example.com":
            return httpx.Response(
                302, headers={"Location": "http://127.0.0.1:8000/admin"}
            )
        return httpx.Response(200, html="<p>internal</p>")

    _patch_transport(monkeypatch, handler)
    with pytest.raises(HTTPException):
        await url_fetch.fetch_job_page_text("https://jobs.example.com/1")
    assert "127.0.0.1" not in hits


@pytest.mark.anyio
async def test_public_redirect_is_followed(monkeypatch):
    body = "<p>" + "We build Python APIs. " * 10 + "</p>"

    def handler(req):
        if req.url.path == "/old":
            return httpx.Response(301, headers={"Location": "/new"})
        return httpx.Response(200, html=body)

    _patch_transport(monkeypatch, handler)
    out = await url_fetch.fetch_job_page_text("https://jobs.example.com/old")
    assert "Python APIs" in out["text"]


@pytest.mark.anyio
async def test_redirect_loop_stops(monkeypatch):
    _patch_transport(
        monkeypatch, lambda req: httpx.Response(302, headers={"Location": "/loop"})
    )
    with pytest.raises(HTTPException) as e:
        await url_fetch.fetch_job_page_text("https://jobs.example.com/loop")
    assert e.value.status_code == 422


# ── every CV field that reaches the .tex is escaped (not only bullets) ──────

_EVIL = r"\input{/etc/passwd}^^5c"


def test_cv_dates_and_grade_are_escaped():
    from services.cv_latex_boilerplate import personalize_boilerplate

    user = {
        "cv": {
            "structured": {
                "name": "Riley",
                "experience": [
                    {
                        "title": "Dev",
                        "company": "Acme",
                        "start": _EVIL,
                        "end": _EVIL,
                        "bullets": ["x"],
                    }
                ],
                "projects": [
                    {"name": "Bot", "start": _EVIL, "end": "", "bullets": ["x"]}
                ],
                "education": [
                    {
                        "degree": "BSc",
                        "institution": "Uni",
                        "start": _EVIL,
                        "end": _EVIL,
                        "grade": _EVIL,
                    }
                ],
            }
        }
    }
    tex = personalize_boilerplate(user)
    assert r"\input{" not in tex
    assert "^^5c" not in tex


def test_numeric_cv_fields_still_render():
    """Parsed CV JSON may store years/grades as numbers; escaping must not crash."""
    from services.cv_latex_boilerplate import _date_range_line, personalize_boilerplate

    assert _date_range_line(2021, 2023) == r" \hfill 2021--2023"
    assert _latex_escape(0) == "0"
    user = {
        "cv": {
            "structured": {
                "name": "Riley",
                "education": [
                    {
                        "degree": "BSc",
                        "institution": "Uni",
                        "start": 2017,
                        "end": 2021,
                        "grade": 3.8,
                    }
                ],
            }
        }
    }
    tex = personalize_boilerplate(user)
    assert "2017--2021" in tex and "3.8" in tex


@pytest.mark.anyio
async def test_jooble_page_fetch_never_follows_redirect_inward(monkeypatch):
    """Crawler fetches third-party listing URLs and STORES the page text, so an
    unchecked redirect would be a full-read SSRF (e.g. cloud metadata in a JD)."""
    import ipaddress

    from services import jooble_crawler

    hits = []

    def handler(req):
        hits.append(req.url.host)
        if req.url.host == "jobs.example.com":
            return httpx.Response(
                302, headers={"Location": "http://169.254.169.254/latest/meta-data/"}
            )
        return httpx.Response(200, html="<p>" + "SECRET-METADATA " * 20 + "</p>")

    monkeypatch.setattr(
        url_fetch,
        "_resolve_host_ips",
        lambda h: [
            ipaddress.ip_address("93.184.216.34" if h == "jobs.example.com" else h)
        ],
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        text = await jooble_crawler._fetch_full_text(
            client, "https://jobs.example.com/1"
        )
    assert "SECRET-METADATA" not in text
    assert "169.254.169.254" not in hits


@pytest.mark.anyio
async def test_jooble_page_fetch_follows_public_redirect(monkeypatch):
    import ipaddress

    from services import jooble_crawler

    def handler(req):
        if req.url.path == "/old":
            return httpx.Response(301, headers={"Location": "/new"})
        return httpx.Response(200, html="<p>" + "Python backend role. " * 10 + "</p>")

    monkeypatch.setattr(
        url_fetch,
        "_resolve_host_ips",
        lambda h: [ipaddress.ip_address("93.184.216.34")],
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        text = await jooble_crawler._fetch_full_text(
            client, "https://jobs.example.com/old"
        )
    assert "Python backend role" in text


# "From a link" cut the page at 6,000 characters without a word.
@pytest.mark.anyio
@pytest.mark.parametrize("length,cut", [(6800, False), (19000, False), (21000, True)])
async def test_link_text_keeps_20000_characters_and_says_when_cut(
    monkeypatch, length, cut
):
    body = "<p>" + "a" * (length - 15) + " Fluent German.</p>"
    _patch_transport(monkeypatch, lambda req: httpx.Response(200, html=body))
    out = await url_fetch.fetch_job_page_text("https://jobs.example.com/1")
    assert len(out["text"]) == min(length, 20000)
    assert out["truncated"] is cut
    assert ("Fluent German." in out["text"]) is not cut
