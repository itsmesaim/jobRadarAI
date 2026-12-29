"""LaTeX injection, limits and bad input for every PDF, using the real Tectonic binary inside
the same bubblewrap jail production uses (latex_sandbox="require"). Only canary values."""

import os
import shutil
import subprocess
import threading
import time

import fitz
import pytest

from config import settings
from services import cv_latex_boilerplate as bp
from services import pdf_compile
from services.latex_template_safe import sanitize_and_validate_latex
from tests.conftest import needs_tectonic
from tests.test_apply_pack_graph import _draft

CANARY = "zzleakzz"


@pytest.fixture(autouse=True)
def jail(monkeypatch):
    monkeypatch.setattr(settings, "latex_sandbox", "require")
    if pdf_compile.TECTONIC_BIN.exists():  # without it the compile tests are skipped
        assert shutil.which("bwrap"), "bubblewrap missing: the jail cannot be tested"


@pytest.fixture
def secret(tmp_path):
    path = tmp_path / "canary.txt"
    path.write_text(CANARY)
    return path


def pdf_text(pdf: bytes) -> str:
    with fitz.open(stream=pdf, filetype="pdf") as doc:
        return "".join(p.get_text() for p in doc)


def doc(body: str) -> str:
    return "\\documentclass{article}\\begin{document}x " + body + "\\end{document}"


def payloads(path) -> list[str]:
    return [
        rf"\input{{{path}}}",
        rf"^^5cinput^^7b{path}^^7d",
        rf"}}{{\input{{{path}}}}}",
        r"\immediate\write18{id}",
        r"\def\x{\x}\x",
        "$x^2$ # 50% & _ ~ ^ \\ { }",
        "nul\x00 bell\x07 formfeed\x0c zero\u200bwidth \u202ertl",
    ]


def hostile_user(evil: str) -> dict:
    structured = {
        "name": evil,
        "location": evil,
        "phone": evil,
        "email": evil,
        "summary": evil,
        "links": {"website": evil, "github": evil, "linkedin": evil},
        "skills": [{"category": evil, "items": [evil]}],
        "experience": [
            {
                "title": evil,
                "company": evil,
                "start": evil,
                "end": evil,
                "bullets": [evil],
            }
        ],
        "projects": [
            {"name": evil, "description": evil, "tech": [evil], "bullets": [evil]}
        ],
        "education": [
            {
                "degree": evil,
                "institution": evil,
                "start": evil,
                "end": evil,
                "grade": evil,
            }
        ],
    }
    return {"name": evil, "cv": {"structured": structured}, "visa_status": evil}


# ── CV, job post and model output through every built-in PDF ────────────────


@needs_tectonic
@pytest.mark.parametrize("n", range(7))
def test_hostile_cv_in_master_pdf(secret, n):
    tex = bp.personalize_boilerplate(hostile_user(payloads(secret)[n]))
    pdf, _ = pdf_compile.compile_tex_to_pdf(tex)
    assert CANARY not in pdf_text(pdf)


@needs_tectonic
@pytest.mark.parametrize("n", range(7))
def test_hostile_post_and_model_output_in_pack_pdfs(secret, n):
    evil = payloads(secret)[n]
    user = hostile_user("Riley")
    job = {"title": evil, "company": evil, "location": evil, "full_text": evil}
    content = _draft(summary=evil, bullet=evil)
    content.cover_letter.strongest_match = evil
    content.cover_letter.close = evil
    cv_pdf = bp.compile_apply_pack_cv_pdf(user, job, content)[0]
    letter = bp.compile_apply_pack_cover_letter_pdf(user, job, content)
    assert CANARY not in pdf_text(cv_pdf) + pdf_text(letter)


@needs_tectonic
@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/a%20b",
        "https://example.com/#top",
        "https://example.com/a&b$c",
        "https://example.com/a'b(c)*",
    ],
)
def test_odd_but_allowed_links_still_compile(url):
    user = hostile_user("Riley")
    user["cv"]["structured"]["links"] = {"website": url, "github": url, "linkedin": url}
    pdf_compile.compile_tex_to_pdf(bp.personalize_boilerplate(user))


# ── uploaded templates: the blocklist ───────────────────────────────────────


def template(body: str) -> str:
    return (
        "\\documentclass{article}\n\\begin{document}\nNAME_PLACEHOLDER\n"
        "{{{SUMMARY_PLACEHOLDER}}}\n{{{EXPERIENCE_PLACEHOLDER}}}\n"
        + body
        + "\n\\end{document}\n"
    )


BYPASSES = [
    r"\makeatletter\UseName{@@input} /proc/1/environ ",
    r"\makeatletter\csuse{@@input} /etc/hostname ",
    r"\def\x{\x}\x",
    r"\loop\iftrue\repeat",
]


@pytest.mark.parametrize("body", BYPASSES)
def test_blocklist_rejects(body):
    with pytest.raises(ValueError):
        sanitize_and_validate_latex(template(body))


# ── the jail itself (validator skipped: assume an attacker got past it) ─────


@needs_tectonic
def test_jail_cannot_read_a_file_outside_it(secret):
    try:
        pdf, _ = pdf_compile.compile_tex_to_pdf(doc(rf"\input{{{secret}}}"))
    except pdf_compile.PdfCompileError:
        return
    assert CANARY not in pdf_text(pdf)


# Passes the upload validator: no blocked word is written literally.
ENV_READ = (
    r"\makeatletter\newread\f\@nameuse{openin}\f=/proc/1/environ "
    r"\@nameuse{readline}\f to\l \sloppy\l \@nameuse{closein}\f "
)


@needs_tectonic
def test_uploaded_template_cannot_read_server_environment(monkeypatch):
    """Validator, template builder and the production jail, as for a real upload.
    The API loads .env into its environment (main.py:18). Fake environment here: the
    compile gets only a canary, so no real value can reach the PDF."""
    monkeypatch.setattr(os, "environ", {"PATH": "/usr/bin", "SECRETKEY": CANARY})
    try:
        stored = sanitize_and_validate_latex(template(ENV_READ))
    except ValueError:
        return  # refused at upload
    tex = bp.personalize_boilerplate(
        {"name": "Riley", "cv_latex_template": stored, "cv": {}}
    )
    try:
        pdf, _ = pdf_compile.compile_tex_to_pdf(tex)
    except pdf_compile.PdfCompileError as e:
        assert CANARY not in str(e)
        return
    assert CANARY not in pdf_text(pdf).replace("\n", "").replace(" ", "")


@needs_tectonic
def test_shell_escape_runs_nothing(tmp_path):
    marker = tmp_path / "ran"
    try:
        pdf_compile.compile_tex_to_pdf(doc(rf"\immediate\write18{{touch {marker}}}"))
    except pdf_compile.PdfCompileError:
        pass
    assert not marker.exists()


@needs_tectonic
def test_endless_compile_is_killed_and_leaves_nothing_running(monkeypatch):
    jails, command = [], pdf_compile._sandbox_command
    monkeypatch.setattr(
        pdf_compile, "_sandbox_command", lambda w: (jails.append(w), command(w))[1]
    )
    start = time.monotonic()
    with pytest.raises(pdf_compile.PdfCompileError):
        pdf_compile.compile_tex_to_pdf(doc(r"\def\x{\x}\x"), timeout_s=5)
    assert time.monotonic() - start < 15
    time.sleep(1)
    # Only this test's jail: its folder is in the command line of bwrap, outside and
    # inside. With the inside bwrap gone, the kernel has ended everything in the jail.
    left = subprocess.run(["pgrep", "-f", str(jails[0])], capture_output=True)
    assert left.returncode != 0, "a jailed tectonic process is still running"


@needs_tectonic
def test_memory_limit_reaches_the_jailed_compile(monkeypatch):
    """Positive control: with far too little memory even a tiny document must fail."""
    monkeypatch.setattr(pdf_compile, "_MEMORY_BYTES", 64 * 1024 * 1024)
    with pytest.raises(pdf_compile.PdfCompileError):
        pdf_compile.compile_tex_to_pdf(doc(""))


@needs_tectonic
def test_long_cv_and_own_template_compile_within_the_limits():
    user = hostile_user("Riley Developer " * 20)
    user["cv"]["structured"]["experience"] *= 8
    pdf_compile.compile_tex_to_pdf(bp.personalize_boilerplate(user))
    own = {
        "name": "Riley",
        "cv_latex_template": template("\\newcommand{\\hi}{hello} \\hi"),
        "cv": {},
    }
    tex = bp.personalize_boilerplate(own)
    assert tex.startswith(pdf_compile.CUSTOM_MARKER)
    assert "Riley" in pdf_text(pdf_compile.compile_tex_to_pdf(tex)[0])


def test_own_templates_never_take_every_slot(monkeypatch):
    release, started = threading.Event(), []

    def slow(tex, timeout_s):
        started.append(tex)
        release.wait(5)
        return b"", 1

    monkeypatch.setattr(pdf_compile, "_compile", slow)
    monkeypatch.setattr(pdf_compile, "_SLOTS", threading.BoundedSemaphore(3))
    monkeypatch.setattr(pdf_compile, "_CUSTOM_SLOTS", threading.BoundedSemaphore(2))
    monkeypatch.setattr(pdf_compile, "_CUSTOM_WAIT_S", 0.2)
    own = pdf_compile.CUSTOM_MARKER + "x"
    threads = [
        threading.Thread(target=pdf_compile.compile_tex_to_pdf, args=(own,))
        for _ in range(2)
    ]
    for t in threads:
        t.start()
    time.sleep(0.2)
    with pytest.raises(pdf_compile.PdfBusyError):
        pdf_compile.compile_tex_to_pdf(own)
    builtin = threading.Thread(target=pdf_compile.compile_tex_to_pdf, args=("y",))
    builtin.start()
    time.sleep(0.2)
    assert "y" in started, "a built-in export could not start"
    release.set()
    for t in [*threads, builtin]:
        t.join()


@pytest.mark.parametrize(
    "body",
    [
        r"\def\a#1{\a{#1}}",
        r"\gdef\again{x\again}",
        r"\newcommand{\x}{\x}",
        r"\renewcommand*\x[1]{y\x{#1}}",
    ],
)
def test_self_calling_commands_refused(body):
    with pytest.raises(ValueError):
        sanitize_and_validate_latex(template(body))


@pytest.mark.parametrize(
    "body",
    [
        r"\def\a{\ab} \newcommand{\role}[2]{\textbf{#1} #2}",
        r"\newcommand{\loopback}{x} \renewcommand{\labelitemi}{--}",
    ],
)
def test_ordinary_definitions_still_accepted(body):
    sanitize_and_validate_latex(template(body))


@pytest.mark.parametrize("preset", ["classic", "slate"])
def test_built_in_templates_pass_the_upload_check(preset):
    tex = bp._boilerplate_for_user({"cv_template_preset": preset})
    sanitize_and_validate_latex(tex)
