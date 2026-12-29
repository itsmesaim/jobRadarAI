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

import asyncio
import hashlib
import json
import logging
import re
import resource
import shutil
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import fitz  # PyMuPDF, already a dependency, see services/cv_parser.py

from config import settings

logger = logging.getLogger(__name__)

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

    public = ""  # a message that is safe and useful to show the user


class PdfGlyphError(PdfCompileError):
    """Letters none of our fonts has."""

    def __init__(self, letters: str):
        self.public = (
            f"Our PDF fonts cannot print these characters: {letters}. "
            "Replace them and try again."
        )
        super().__init__(self.public)


BUSY_MESSAGE = "PDF export is busy right now. Try again in a moment."


class PdfBusyError(PdfCompileError):
    """Every compile slot stayed taken for the whole wait. Safe to show users."""

    def __init__(self):
        super().__init__(BUSY_MESSAGE)


# At most this many LaTeX compiles at once, across apply packs, CV preview and PDF export.
# The rest wait up to latex_queue_wait_s, then get PdfBusyError (HTTP 503, no charge).
_SLOTS = threading.BoundedSemaphore(max(1, settings.latex_max_concurrent))

# A user's own template can loop in ways the upload check cannot see, so those never take
# every slot: one stays free for the built-in templates. _boilerplate_for_user puts the
# marker on them.
CUSTOM_MARKER = "%jobradar-custom-template\n"
_CUSTOM_SLOTS = threading.BoundedSemaphore(max(1, settings.latex_max_concurrent - 1))
_CUSTOM_WAIT_S = 5  # short: the wait occupies a pool thread built-in exports also use

# A warm compile takes about 3s and 340 MB of address space; a loop is cut off here.
COMPILE_TIMEOUT_S = 30
_MEMORY_BYTES = 1024 * 1024 * 1024

# Characters XeTeX stops on ("invalid character") or cannot be written as UTF-8. They come
# from pasted job posts, PDF-extracted CVs and model output, and mean nothing on a page.
_CONTROL_CHARS = re.compile(
    "[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ud800-\udfff\ufffe\uffff]"
)


# Compiles started by the PDF routes run on their own threads, as many as there are slots.
# The rest wait in this pool's queue, not in a thread of the shared default pool that DNS
# checks and admin tasks use, so a pile of downloads cannot starve them.
_POOL = ThreadPoolExecutor(
    max_workers=max(1, settings.latex_max_concurrent), thread_name_prefix="pdf"
)
_INFLIGHT: dict[tuple, "asyncio.Future"] = {}
# Longest a caller waits for a compile that has not started or finished: queue + compile.
_WAIT_S = settings.latex_queue_wait_s + 90


def pdf_key(kind: str, user: dict, job_id: str, parsed) -> tuple:
    """Same key only when the PDF would come out the same: same user, job, kind, pack
    content and CV/template settings. A changed pack or CV never reuses an older compile.
    """
    content = (
        parsed.model_dump(mode="json") if hasattr(parsed, "model_dump") else parsed
    )
    mine = {
        k: user.get(k)
        for k in (
            "name",
            "cv",
            "cv_template_preset",
            "cv_sections",
            "cv_latex_template",
        )
    }
    digest = hashlib.sha256(
        json.dumps([content, mine], sort_keys=True, default=str).encode()
    ).hexdigest()
    return (kind, str(user.get("_id")), str(job_id), digest)


async def compile_once(key: tuple, work):
    """Run `work` (a blocking compile) on the PDF pool. Requests with the same key that
    arrive while it runs wait for that one result instead of starting their own compile.
    A failure goes to every waiter; the next request after that compiles again."""
    loop = asyncio.get_running_loop()
    fut = _INFLIGHT.get(key)
    if fut is None:
        fut = asyncio.ensure_future(loop.run_in_executor(_POOL, work))
        _INFLIGHT[key] = fut

        def _done(f):
            _INFLIGHT.pop(key, None)
            if not f.cancelled():
                f.exception()  # mark retrieved, even if every waiter gave up

        fut.add_done_callback(_done)
    try:
        # shield: one waiter hanging up must not cancel the compile the others wait on
        return await asyncio.wait_for(asyncio.shield(fut), _WAIT_S)
    except asyncio.TimeoutError:
        raise PdfBusyError()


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
    # Inherited by bwrap and tectonic: a memory bomb fails instead of taking the server's RAM.
    resource.setrlimit(resource.RLIMIT_AS, (_MEMORY_BYTES, _MEMORY_BYTES))


def compile_tex_to_pdf(
    tex: str, timeout_s: int = COMPILE_TIMEOUT_S
) -> tuple[bytes, int]:
    """Compiles a LaTeX document to PDF, returns (pdf_bytes, page_count).

    Runs in a throwaway temp directory inside a bubblewrap jail (see _sandbox_command),
    no shell-escape (Tectonic doesn't support \\write18 by default), at most
    latex_max_concurrent at once. page_count is read back via PyMuPDF so callers can
    check for page overflow immediately, not as an afterthought.
    """
    custom = tex.startswith(CUSTOM_MARKER)
    if custom and not _CUSTOM_SLOTS.acquire(
        timeout=min(_CUSTOM_WAIT_S, settings.latex_queue_wait_s)
    ):
        raise PdfBusyError()
    try:
        if not _SLOTS.acquire(timeout=settings.latex_queue_wait_s):
            raise PdfBusyError()
        try:
            return _compile(tex, timeout_s)
        finally:
            _SLOTS.release()
    finally:
        if custom:
            _CUSTOM_SLOTS.release()


# Scripts and symbols the template fonts (Latin Modern) lack, and the font that has them.
# ponytail: XeTeX has no automatic font fallback, so these runs are wrapped here. Arabic
# and Indic scripts need shaping and direction support too: not covered, they are refused.
_FALLBACKS = (
    (
        "cvwide",
        "DejaVu Sans",
        "\u0370-\u052f\u20a0-\u20ab\u20ad-\u20cf\u2190-\u22ff\u2500-\u27bf",
    ),
    (
        "cvcjk",
        "Noto Sans CJK SC",
        "\u1100-\u11ff\u2e80-\u9fff\uac00-\ud7af\uf900-\ufaff\uff00-\uffef",
    ),
)
_CJK_PAIR = re.compile("(?<=[\u3040-\u9fff])(?=[\u3040-\u9fff])")
_UNPRINTABLE = re.compile(r'could not represent character "(.)"')


def _add_fallback_fonts(tex: str) -> str:
    """Define and apply a fallback font, only for the runs this document really has."""
    head, begin, body = tex.partition("\\begin{document}")
    # Chinese and Japanese have no spaces: allow a line break between two characters.
    # (XeTeX's own line breaking needs ICU data the sandboxed engine does not have.)
    # ponytail: no kinsoku rules, so punctuation can start a line.
    body = _CJK_PAIR.sub(lambda m: "\\hskip 0pt plus 1pt{}", body)
    setup = ""
    for command, font, ranges in _FALLBACKS:
        body, found = re.subn(
            f"[{ranges}]+", lambda m: f"{{\\{command} {m.group()}}}", body
        )
        if found:
            setup += (
                f"\\IfFontExistsTF{{{font}}}{{\\newfontfamily\\{command}{{{font}}}}}"
                f"{{\\newcommand\\{command}{{}}}}\n"
            )
    if not setup:
        return tex
    return f"{head}\\usepackage{{fontspec}}\n{setup}{begin}{body}"


def _compile(tex: str, timeout_s: int) -> tuple[bytes, int]:
    TECTONIC_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="jobradar_tex_") as tmp:
        tmp_path = Path(tmp)
        tex_path = tmp_path / "doc.tex"
        tex_path.write_text(
            _add_fallback_fonts(_CONTROL_CHARS.sub(" ", tex)), encoding="utf-8"
        )
        cmd = _sandbox_command(tmp_path)
        # Never os.environ: it holds every secret from .env, and the jail's first process
        # keeps what it was started with (readable from TeX at /proc/1/environ).
        env = {
            "PATH": "/usr/bin:/bin",
            "HOME": tmp,
            "TECTONIC_CACHE_DIR": str(TECTONIC_CACHE_DIR),
        }

        try:
            result = subprocess.run(
                cmd,
                cwd=tmp_path,
                capture_output=True,
                timeout=timeout_s,
                text=True,
                errors="replace",  # the log can cut a letter in half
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

        # A missing letter would leave a name or a word as blank space: stop. A missing
        # symbol or emoji is only logged.
        missing = sorted(set(_UNPRINTABLE.findall(result.stderr)))
        letters = [c for c in missing if c.isalpha()]
        if letters:
            raise PdfGlyphError(" ".join(letters[:10]))
        if missing:
            logger.warning("pdf: no glyph for %s", " ".join(missing[:20]))

        pdf_bytes = pdf_path.read_bytes()
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        page_count = doc.page_count
        doc.close()
        return pdf_bytes, page_count


def sandbox_selfcheck() -> dict:
    """{ok, error}: one real document per built-in template, through the real jail.

    Used at startup and by Admin. A bare "article" compile passed while every 11pt cover
    letter failed (size11.clo was never cached), so this compiles the letters too."""
    from services.cv_latex_boilerplate import warm_documents

    for name, tex in warm_documents():
        try:
            _compile(tex, 60)
        except Exception as exc:
            return {"ok": False, "error": f"{name}: {str(exc)[:260]}"}
    return {"ok": True, "error": ""}
