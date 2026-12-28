"""What a CV file turns into before a model reads it: a real CV keeps all its text, and
only what a person could not see or read is dropped."""

import fitz
import pytest

from services import cv_parser

LINES = [
    "Riley Developer",
    "Python, FastAPI, MongoDB",
    "Acme 2020 - 2024",
    "Café Zürich",
]
WHITE, BLACK, GREY = (1, 1, 1), (0, 0, 0), (0.6, 0.6, 0.6)


def pdf(*draw, rotate=0) -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    draw_all = draw or ()
    for n, line in enumerate(LINES):
        page.insert_text((72, 72 + 20 * n), line, fontsize=11)
    for step in draw_all:
        step(page)
    page.set_rotation(rotate)
    return doc.tobytes()


def text(at, words, **kw):
    return lambda page: page.insert_text(at, words, **kw)


def read(data: bytes) -> str:
    return cv_parser.extract_text(data, "pdf")


@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
def test_a_normal_cv_reads_exactly_as_before(rotate):
    data = pdf(rotate=rotate)
    with fitz.open(stream=data, filetype="pdf") as doc:
        assert read(data) == doc[0].get_text().strip()


def test_white_on_a_dark_sidebar_and_grey_and_small_print_stay():
    def sidebar(page):
        page.draw_rect(fitz.Rect(400, 60, 590, 300), fill=(0.1, 0.1, 0.3))
        page.insert_text((410, 90), "SIDEBARSKILL", color=WHITE, fontsize=10)

    out = read(
        pdf(
            sidebar,
            text((72, 200), "GREYTEXT", color=GREY),
            text((72, 220), "SMALLPRINT", fontsize=6),
        )
    )
    assert all(w in out for w in ["SIDEBARSKILL", "GREYTEXT", "SMALLPRINT", *LINES])


@pytest.mark.parametrize(
    "hidden", [{"color": WHITE}, {"fontsize": 1}, {"color": WHITE, "fontsize": 1}]
)
def test_unseen_text_is_dropped_and_the_rest_kept(hidden):
    out = read(pdf(text((72, 300), "ZZHIDDEN", **hidden)))
    assert "ZZHIDDEN" not in out and all(line in out for line in LINES)


def test_the_text_layer_under_a_scan_stays():
    def scan(page):
        shot = fitz.open()
        other = shot.new_page()
        other.insert_text((72, 72), "SCANNEDWORDS", fontsize=14)
        page.insert_image(page.rect, pixmap=other.get_pixmap(dpi=100))
        page.insert_text((72, 72), "OCRLAYER", fontsize=14, render_mode=3)

    doc = fitz.open()
    scan(doc.new_page())
    assert "OCRLAYER" in read(doc.tobytes())


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16", "cp1252"])
def test_ordinary_text_files_are_still_read(encoding):
    data = "\n".join(LINES).encode(encoding)
    assert "Python, FastAPI" in cv_parser.extract_text(data, "txt")


def test_binary_junk_is_refused():
    with pytest.raises(ValueError, match="not a readable"):
        cv_parser.extract_text(bytes(range(256)) * 10, "txt")
