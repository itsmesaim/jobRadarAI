"""A PDF compile must never see the API's secrets. The API loads .env into its environment,
and the jail's first process keeps whatever environment it was started with (--clearenv
does not reach it), readable at /proc/1/environ. Only fake values here."""

import os
import subprocess
from pathlib import Path

import fitz
import pytest

from config import settings
from services import pdf_compile
from services.latex_template_safe import sanitize_and_validate_latex
from tests.conftest import needs_tectonic

SECRET = "zzfakesecretzz"


@pytest.fixture
def server_env(monkeypatch):
    """The API's environment holds secrets. Replaced whole, so nothing real is in play."""
    monkeypatch.setattr(
        os, "environ", {"PATH": "/usr/bin:/bin", "OPENAI_API_KEY": SECRET}
    )
    monkeypatch.setattr(settings, "latex_sandbox", "require")


def test_compile_process_gets_only_three_variables(server_env, monkeypatch):
    """Runs without Tectonic, so CI checks it too."""
    seen = {}

    def fake_run(cmd, **kw):
        seen.update(kw["env"])
        raise subprocess.TimeoutExpired(cmd, 1)

    monkeypatch.setattr(pdf_compile, "_sandbox_command", lambda work: ["x"])
    monkeypatch.setattr(pdf_compile.subprocess, "run", fake_run)
    with pytest.raises(pdf_compile.PdfCompileError):
        pdf_compile.compile_tex_to_pdf("x")
    assert set(seen) == {"PATH", "HOME", "TECTONIC_CACHE_DIR"}
    assert SECRET not in "".join(seen.values())


def read_file_tex(path: str) -> str:
    """Prints a file verbatim. Skips the template check on purpose: the jail must hold
    even when a template gets past it."""
    return (
        "\\documentclass{article}\\begin{document}\\newread\\f "
        f"\\openin\\f={path} \\ifeof\\f NOFILE\\else\\readline\\f to\\l \\sloppy\\l\\fi "
        "\\end{document}"
    )


def pdf_text(tex: str) -> str:
    pdf, _ = pdf_compile.compile_tex_to_pdf(tex)
    with fitz.open(stream=pdf, filetype="pdf") as doc:
        return "".join(p.get_text() for p in doc).replace("\n", "").replace(" ", "")


@needs_tectonic
@pytest.mark.parametrize("pid", ["self", "1", "2", "3"])
def test_fake_secret_is_not_in_any_proc_environ(server_env, pid):
    assert SECRET not in pdf_text(read_file_tex(f"/proc/{pid}/environ"))


@needs_tectonic
def test_the_proc_read_really_works(server_env):
    """Positive control: without it the test above could pass because nothing was read."""
    assert "TECTONIC" in pdf_text(read_file_tex("/proc/1/environ"))


@needs_tectonic
def test_env_file_is_not_in_the_jail(server_env, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(f"KEY={SECRET}")
    for path in (env_file, Path(__file__).resolve().parent.parent / ".env"):
        assert "NOFILE" in pdf_text(read_file_tex(str(path)))


def template(body: str) -> str:
    return (
        "\\documentclass{article}\n\\begin{document}\nNAME_PLACEHOLDER\n"
        "{{{SUMMARY_PLACEHOLDER}}}\n{{{EXPERIENCE_PLACEHOLDER}}}\n"
        + body
        + "\n\\end{document}\n"
    )


@pytest.mark.parametrize(
    "body",
    [
        r"\makeatletter\newread\f\@nameuse{openin}\f=/proc/1/environ ",
        r"\makeatletter\@nameuse{@@input} /proc/1/environ ",
        r"\UseName{@@input} /proc/1/environ ",
        r"\csuse{@@input} /proc/1/environ ",
        r"\makeatletter\@namedef{x}{y}",
        r"\cslet{x}{openin}",
        r"\letcs\x{openin}",
        r"\csletcs{x}{openin}",
        r"\ExpandArgs{c}\show{openin}",
        r"\use:c {openin}",
        r"\begin{@@input} /proc/1/environ \end{@@input}",
        r"\begin{input} /proc/1/environ \end{input}",
        r"\begin {openin}\end{openin}",
        r"\def\a{inp}\begin{\a ut}",
        r"\let\b\begin \b{input}",
    ],
)
def test_indirect_command_tricks_are_refused(body):
    with pytest.raises(ValueError, match="disallowed"):
        sanitize_and_validate_latex(template(body))


def test_ordinary_environments_still_pass():
    sanitize_and_validate_latex(
        template(
            r"\begin{itemize}\item a\end{itemize} \begin{tabular*}{3cm}{l}b\end{tabular*} "
            r"\begin {center}c\end {center} \begingroup\endgroup"
        )
    )
