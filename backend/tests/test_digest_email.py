"""'Apply soon' digest e-mail: snapshot + behaviour of services/digest_email.py.

Snapshots: tests/snapshots/apply_digest.{html,txt}. After an intended layout
change, regenerate and review the diff:
    UPDATE_SNAPSHOTS=1 uv run --extra dev pytest tests/test_digest_email.py
"""

import os
import re
from dataclasses import replace
from pathlib import Path

import pytest

from services import digest_email as de

SNAP = Path(__file__).parent / "snapshots"


@pytest.mark.parametrize(
    "ext,render", [("html", de.render_html), ("txt", de.render_text)]
)
def test_snapshot(ext, render, monkeypatch):
    from config import settings

    monkeypatch.setattr(
        settings, "app_name", "Candour"
    )  # snapshots are written for this name
    got = render(de.sample_digest())
    path = SNAP / f"apply_digest.{ext}"
    if os.environ.get("UPDATE_SNAPSHOTS") == "1":
        path.write_text(got, encoding="utf-8")
    assert path.exists(), "missing snapshot: run with UPDATE_SNAPSHOTS=1"
    assert got == path.read_text(encoding="utf-8")


def test_header_summary_and_more():
    d = de.sample_digest()
    html, text = de.render_html(d), de.render_text(d)
    for out in (html, text):
        assert "4 strong matches today" in out
        assert "263 roles scoring 7+/10 in your pipeline. Morning digest." in out
        assert "+259 more" in out
    assert ">12<" in html and ">263<" in html and ">3<" in html  # stat boxes
    assert html.count("Open apply pack") == 4
    assert "https://jobradar.example.com/jobs/6750a1f0c0ffee0000000001" in html


def test_one_match_and_no_more_section():
    d = replace(de.sample_digest(), total_count=1, jobs=de.sample_digest().jobs[:1])
    html = de.render_html(d)
    assert "1 strong match today" in html and "+0 more" not in html
    assert "Open full pipeline" in html
    assert de.subject(d) == "Apply soon: 1 high-scoring job waiting"


def test_subject_unchanged_from_old_digest():
    assert de.subject(de.sample_digest()) == (
        "Apply soon: 4 top matches (+259 more) scoring 7+/10"
    )


@pytest.mark.parametrize(
    "score,color",
    [
        (9.2, "#15803d"),
        (8.5, "#15803d"),
        (8.4, "#2563eb"),
        (7, "#2563eb"),
        (6.9, "#64748b"),
        (None, "#64748b"),
    ],
)
def test_score_badge_colour(score, color):
    assert de.score_color(score) == color


@pytest.mark.parametrize(
    "loc,mode",
    [
        ("Berlin (Hybrid)", "Hybrid"),
        ("Remote", "Remote"),
        ("London (Remote)", "Remote"),
        ("Dublin", ""),
        ("", ""),
    ],
)
def test_work_mode_tag(loc, mode):
    assert de.work_mode(loc) == mode


@pytest.mark.parametrize(
    "loc,place",
    [
        ("Berlin, Germany (Hybrid)", "Berlin, Germany"),
        ("Remote", ""),
        ("Remote - Europe", "Europe"),
        ("London", "London"),
    ],
)
def test_location_drops_words_the_tag_shows(loc, place):
    assert de._place(loc) == place


@pytest.mark.parametrize(
    "days,label",
    [
        (0, "Posted today"),
        (1, "Posted yesterday"),
        (5, "Posted 5 days ago"),
        (None, ""),
        (-1, ""),
    ],
)
def test_posted_label(days, label):
    assert de.posted_label(days) == label


@pytest.mark.parametrize(
    "hour,slot",
    [
        (8, "Morning"),
        (11, "Morning"),
        (12, "Afternoon"),
        (16, "Afternoon"),
        (17, "Evening"),
        (23, "Evening"),
    ],
)
def test_slot_for_hour(hour, slot):
    assert de.slot_for_hour(hour) == slot


def test_scraped_text_is_escaped_and_bad_links_dropped():
    bad = de.DigestJob(
        "x1",
        '<img src=x onerror="alert(1)">',
        "A&B <Co>",
        "<b>Remote</b>",
        9,
        'https://x.example/?a="><script>',
        "<i>fits</i>",
        2,
    )
    evil = de.DigestJob("x2", "Dev", "Co", "", 8, "javascript:alert(1)", "", None)
    d = replace(de.sample_digest(), jobs=[bad, evil], total_count=2)
    html, text = de.render_html(d), de.render_text(d)
    assert "<img" not in html and "<script>" not in html and "<i>fits" not in html
    assert "A&amp;B &lt;Co&gt;" in html
    assert 'href="https://x.example/?a=&quot;&gt;&lt;script&gt;"' in html
    assert "javascript:" not in html and "javascript:" not in text
    assert html.count("View job") == 1  # only the http(s) one gets a button


def test_layout_rules_for_email_clients():
    html = de.render_html(de.sample_digest())
    assert "max-width:600px" in html and "<!--[if mso]>" in html
    assert "@media only screen and (max-width:480px)" in html
    assert "<script" not in html.lower() and "<link" not in html.lower()
    assert "<img" not in html.lower()  # reads fine with images off
    # every button is a padded table cell with a bgcolor, not an image
    assert (
        len(re.findall(r'<td align="center" bgcolor="#[0-9a-f]{6}"', html))
        == html.count("Open apply pack") + html.count(">View job<") + 1
    )  # + pipeline button
