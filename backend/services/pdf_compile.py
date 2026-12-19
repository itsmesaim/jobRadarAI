"""
LaTeX -> PDF compilation via a self-hosted Tectonic binary.

Tectonic (github.com/tectonic-typesetting/tectonic) is a self-contained,
statically-linked LaTeX engine, no system TeXLive install needed. The binary
lives at backend/bin/tectonic by default, or wherever TECTONIC_BIN points (not in git, see deploy notes) and fetches/
caches TeX packages into TECTONIC_CACHE_DIR on first use, instant afterward
(measured: ~70s cold with an empty cache, ~1.2s once warm). Deploy should
run one throwaway compile after install to warm the cache ahead of the
first real user request, see deploy notes.
"""

import logging
import os
import resource
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

import fitz  # PyMuPDF, already a dependency, see services/cv_parser.py

from config import settings

log = logging.getLogger("jobradar.latex")

_BACKEND_DIR = Path(__file__).resolve().parent.parent


def _tool_path(configured: str, default: Path) -> Path:
    """TECTONIC_BIN / TECTONIC_CACHE_DIR from the environment or .env; empty keeps the default.
    A relative value is taken from the backend folder."""
    value = (configured or "").strip()
    if not value:
        return default
    path = Path(value).expanduser()
    return path if path.is_absolute() else _BACKEND_DIR / path


TECTONIC_BIN = _tool_path(settings.tectonic_bin, _BACKEND_DIR / "bin" / "tectonic")
TECTONIC_CACHE_DIR = _tool_path(
    settings.tectonic_cache_dir, _BACKEND_DIR / ".tectonic_cache"
)


class PdfCompileError(Exception):
    """Raised when Tectonic fails to produce a PDF."""


BUSY_MESSAGE = "PDF export is busy right now. Try again in a moment."


class PdfBusyError(PdfCompileError):
    """Every compile slot stayed taken for the whole wait. Safe to show users."""

    def __init__(self):
        super().__init__(BUSY_MESSAGE)


# At most this many LaTeX compiles at once, across apply packs, CV preview and PDF export.
# The rest wait up to latex_queue_wait_s, then get PdfBusyError (HTTP 503, no charge).
_SLOTS = threading.BoundedSemaphore(max(1, settings.latex_max_concurrent))


def _sandbox_command(work: Path) -> list[str]:
    """tectonic inside bubblewrap. The jail sees: the tectonic binary, its package cache
    (read only), fonts (read only) and the one temp folder it writes to. No repo, no home,
    no .env, no /etc/passwd, no /tmp of other users, and no network."""
    mode = (settings.latex_sandbox or "require").lower()
    if mode == "off":
        return [str(TECTONIC_BIN), "doc.tex"]
    bwrap = shutil.which("bwrap")
    if not bwrap:
        raise PdfCompileError(
            "LaTeX sandbox (bubblewrap) is not installed; PDF export is disabled until it is."
        )
    cmd = [
        bwrap,
        "--unshare-all",  # user, ipc, pid, net, uts, cgroup: no network, no other processes
        "--die-with-parent",
        "--new-session",
        "--clearenv",
        "--ro-bind",
        str(TECTONIC_BIN),
        "/opt/tectonic/tectonic",
        "--ro-bind",
        str(TECTONIC_CACHE_DIR),
        "/opt/tectonic/cache",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
        "--bind",
        str(work),
        "/work",
        "--chdir",
        "/work",
        "--setenv",
        "TECTONIC_CACHE_DIR",
        "/opt/tectonic/cache",
        "--setenv",
        "HOME",
        "/work",
        "--setenv",
        "PATH",
        "/opt/tectonic",
    ]
    for ro in (
        "/etc/fonts",
        "/usr/share/fonts",
        "/usr/share/texmf/fonts",
        "/var/cache/fontconfig",
        # Public CA bundle: Tectonic 0.17 panics at start without it, even with no network.
        "/etc/ssl/certs",
    ):
        if Path(ro).exists():
            cmd += ["--ro-bind", ro, ro]
    return cmd + ["/opt/tectonic/tectonic", "doc.tex"]


def _limits() -> None:  # runs in the child before exec
    resource.setrlimit(resource.RLIMIT_CPU, (90, 90))
    resource.setrlimit(resource.RLIMIT_FSIZE, (64 * 1024 * 1024, 64 * 1024 * 1024))


def compile_tex_to_pdf(tex: str, timeout_s: int = 60) -> tuple[bytes, int]:
    """Compiles a LaTeX document to PDF, returns (pdf_bytes, page_count).

    Runs in a throwaway temp directory inside a bubblewrap jail (see _sandbox_command),
    no shell-escape (Tectonic doesn't support \\write18 by default), at most
    latex_max_concurrent at once. page_count is read back via PyMuPDF so callers can
    check for page overflow immediately, not as an afterthought.
    """
    if not _SLOTS.acquire(timeout=settings.latex_queue_wait_s):
        raise PdfBusyError()
    try:
        return _compile(tex, timeout_s)
    finally:
        _SLOTS.release()


def _compile(tex: str, timeout_s: int) -> tuple[bytes, int]:
    TECTONIC_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "TECTONIC_CACHE_DIR": str(TECTONIC_CACHE_DIR)}

    with tempfile.TemporaryDirectory(prefix="jobradar_tex_") as tmp:
        tmp_path = Path(tmp)
        tex_path = tmp_path / "doc.tex"
        tex_path.write_text(tex, encoding="utf-8")
        cmd = _sandbox_command(tmp_path)

        try:
            result = subprocess.run(
                cmd,
                cwd=tmp_path,
                capture_output=True,
                timeout=timeout_s,
                text=True,
                env=env,
                preexec_fn=_limits,
            )
        except subprocess.TimeoutExpired as exc:
            raise PdfCompileError(
                f"LaTeX compile timed out after {timeout_s}s"
            ) from exc

        pdf_path = tmp_path / "doc.pdf"
        if result.returncode != 0 or not pdf_path.exists():
            raise PdfCompileError(
                f"LaTeX compile failed (exit {result.returncode}): {result.stderr[-2000:]}"
            )

        pdf_bytes = pdf_path.read_bytes()
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        page_count = doc.page_count
        doc.close()
        return pdf_bytes, page_count


def sandbox_selfcheck() -> dict:
    """{ok, error}: a trivial compile through the real jail. Used at startup and by Admin."""
    try:
        _compile("\\documentclass{article}\\begin{document}ok\\end{document}", 60)
        return {"ok": True, "error": ""}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:300]}
