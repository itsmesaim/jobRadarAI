# ruff: noqa: F811  (pytest fixtures imported from other test files)
"""Nothing one account sends may stop the app for everyone."""

import asyncio
import io
import signal
import time
import zipfile

import fitz
import pytest
from docx import Document

from services import cv_parser, job_age, jd_extract, url_fetch
from services.latex_template_safe import sanitize_and_validate_latex
from services.sandbox import run_limited
from tests.test_refunds import _usage, client  # noqa: F401

DOC = (
    "\\documentclass{article}\n\\begin{document}\nNAME_PLACEHOLDER\n%s\n\\end{document}"
)
BIG = 190_000


def _fill(piece: str, size: int = BIG) -> str:
    return piece * (size // len(piece))


def _quick(fn, *args, limit=2.0):
    """Fail after `limit` seconds. The alarm cuts a runaway regex short."""

    def stop(*_):
        raise AssertionError(f"{fn.__name__} ran over {limit}s")

    before = signal.signal(signal.SIGALRM, stop)
    signal.setitimer(signal.ITIMER_REAL, limit)
    try:
        fn(*args)
    except ValueError:
        pass  # refusing the input is fine, taking half a minute is not
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, before)


@pytest.mark.parametrize(
    "text",
    [
        "x" + "\n" * 19_998 + "x",
        "x" + " \n\t" * 6_600 + "x",
        _fill("A.", 60_000),
        _fill("Acme-", 60_000),
        _fill("about ", 60_000),
        _fill("salary: € ", 60_000),
        "position" + " " * 59_000 + "x",
    ],
    ids=["blank", "mixed blank", "dots", "hyphens", "about", "salary", "label"],
)
def test_reading_a_pasted_page_is_quick(text):
    _quick(jd_extract.extract_fields, text)


@pytest.mark.parametrize(
    "piece",
    [
        "\\def\\a ",
        "\\def\\a{",
        "\\newcommand{\\a}",
        "\\newcommand\\a      ",
        "\\newcommand\\a[",
        "\\begin ",
        "\\end{ ",
    ],
)
def test_checking_a_template_is_quick(piece):
    _quick(sanitize_and_validate_latex, DOC % _fill(piece))
    _quick(sanitize_and_validate_latex, DOC % ("\\newcommand\\a" + " " * BIG))


@pytest.mark.parametrize(
    "body",
    [
        r"\def\loopme{x \loopme}",
        r"\def\a#1\end{y \a}",
        r"\newcommand{\again}[1][x]{ \again }",
        r"\renewcommand*\b {\b}",
    ],
)
def test_a_self_calling_command_is_still_refused(body):
    with pytest.raises(ValueError):
        sanitize_and_validate_latex(DOC % body)


@pytest.mark.parametrize("piece", ["<script", "<!--", "<", "<style>", "<a "])
def test_reading_a_hostile_page_is_quick(piece):
    _quick(job_age._visible_text, _fill(piece, 200_000))


def test_hidden_parts_of_a_page_are_still_left_out():
    page = (
        "<p>Open role</p><SCRIPT>var gone='page not found'</SCRIPT >"
        "<!-- position has been filled --><style>a{}</style><p>Apply today</p>"
        "<template>job has expired</template><script>never closed"
    )
    text = " ".join(job_age._visible_text(page).split())
    assert text == "Open role Apply today never closed"


@pytest.mark.parametrize("piece", ["<title", "<title>", "<p", "<!--", "</", "<a x='"])
def test_reading_a_linked_page_is_quick(piece):
    _quick(url_fetch.page_text, _fill(piece, url_fetch._MAX_BYTES))


def test_a_linked_page_still_gives_its_title_and_text():
    title, text = url_fetch.page_text(
        "<html><head><title> Dev at Acme </title></head><body><script>x</script>"
        "<p>We need  a developer</p></body></html>"
    )
    assert (title, text) == ("Dev at Acme", "We need a developer")


# ── One small CV file ───────────────────────────────────────────────────


def _docx(body_xml: str) -> bytes:
    """A real Word file with its body swapped for `body_xml`."""
    base = io.BytesIO()
    Document().save(base)
    out = io.BytesIO()
    with zipfile.ZipFile(base) as src, zipfile.ZipFile(out, "w", 8) as dst:
        for item in src.infolist():
            data = src.read(item)
            if item.filename == "word/document.xml":
                head = data.decode().split("<w:body>")[0]
                data = f"{head}<w:body>{body_xml}</w:body></w:document>".encode()
            dst.writestr(item.filename, data)
    return out.getvalue()


def _pdf(pages: int, size: tuple[float, float] = (595, 842)) -> bytes:
    doc = fitz.open()
    for n in range(pages):
        page = doc.new_page(width=size[0], height=size[1])
        page.insert_text((72, 72), f"Page {n} Python developer at Acme")
    return doc.tobytes(garbage=3, deflate=True)


PARAGRAPHS = "<w:p><w:r><w:t>a</w:t></w:r></w:p>" * 300_000
HOSTILE = {
    "tiny paragraphs": ("cv.docx", _docx(PARAGRAPHS)),
    "huge page": ("cv.pdf", _pdf(1, (25_000, 25_000))),
}


async def _longest_freeze(work):
    """(result of `work`, the longest time nothing else could run)."""
    worst, done = 0.0, False

    async def tick():
        nonlocal worst
        last = time.monotonic()
        while not done:
            await asyncio.sleep(0.01)
            now = time.monotonic()
            worst, last = max(worst, now - last), now

    ticking = asyncio.ensure_future(tick())
    try:
        return await work, worst
    finally:
        done = True
        await ticking


@pytest.fixture
def fake_model(monkeypatch):
    async def parse(raw_text, user=None):
        return {"name": "Riley", "skills": ["Python"], "raw_length": len(raw_text)}

    monkeypatch.setattr(cv_parser, "parse_cv_with_llm", parse)


@pytest.mark.anyio
@pytest.mark.parametrize("name", list(HOSTILE))
async def test_a_hostile_cv_file_is_refused_quickly_and_costs_no_upload(
    client, fake_model, name
):
    c, db, user = client
    filename, data = HOSTILE[name]
    assert len(data) < 5 * 1024 * 1024
    start = time.monotonic()
    r, freeze = await _longest_freeze(
        c.post("/cv/upload", files={"file": (filename, data)})
    )
    assert r.status_code == 422, r.text
    assert "PDF" in r.json()["detail"]
    assert time.monotonic() - start < 8 and freeze < 0.5, freeze
    assert await _usage(db, user, "cv_uploads") == 0


@pytest.mark.anyio
async def test_a_long_cv_is_read_without_freezing_the_app(client, fake_model):
    c, db, user = client
    r, freeze = await _longest_freeze(
        c.post("/cv/upload", files={"file": ("cv.pdf", _pdf(120))})
    )
    assert r.status_code == 201, r.text
    assert freeze < 0.5, freeze
    text = (await db.users.find_one({"_id": user["_id"]}))["cv"]["raw_text"]
    assert "Page 0 " in text and "Page 39 " in text and "Page 40 " not in text


@pytest.mark.anyio
@pytest.mark.parametrize(
    "job,args",
    [(time.sleep, (30,)), (bytearray, (3 * 1024**3,))],
    ids=["time", "memory"],
)
async def test_the_reader_process_has_a_time_and_memory_limit(job, args):
    start = time.monotonic()
    with pytest.raises(ValueError):
        await run_limited(job, *args, seconds=3)
    assert time.monotonic() - start < 6


@pytest.mark.anyio
async def test_the_upload_reads_the_file_in_the_reader_process(
    client, fake_model, monkeypatch
):
    """A break made here does not reach the reader process, so the upload still works."""

    def in_the_app(data):
        raise AssertionError("the file was read inside the app")

    monkeypatch.setitem(cv_parser._EXTRACTORS, "txt", in_the_app)
    c, _, _ = client
    r = await c.post("/cv/upload", files={"file": ("cv.txt", b"Riley\nPython")})
    assert r.status_code == 201, r.text


@pytest.mark.anyio
async def test_the_memory_limit_stops_a_job_that_is_not_slow():
    # 2 GB is over the limit and takes well under the time allowed.
    with pytest.raises(ValueError):
        await run_limited(eval, "len(bytearray(2 * 1024**3))", seconds=30)


def test_an_odt_that_unpacks_to_far_too_much_is_refused():
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("content.xml", b" " * (cv_parser._MAX_XML_BYTES + 1))
    with pytest.raises(ValueError) as refused:
        cv_parser.extract_text_from_odt(out.getvalue())
    assert str(refused.value) == cv_parser._TOO_BIG
