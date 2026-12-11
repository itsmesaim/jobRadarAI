"""services/job_age.py: posted-date parsing, text-age fallback, stale cutoff."""

from datetime import datetime, timedelta, timezone

import pytest

from config import settings
from services import job_age
from services.job_age import (
    effective_dt,
    is_stale,
    job_age_days,
    parse_dt,
    text_age_days,
)

NOW = datetime.now(timezone.utc)


def _iso(days_ago: int) -> str:
    return (NOW - timedelta(days=days_ago)).isoformat()


# ── parse_dt ────────────────────────────────────────────────────────────────


def test_parse_dt_formats():
    assert parse_dt("2026-12-01T10:00:00Z") == datetime(
        2026, 12, 1, 10, tzinfo=timezone.utc
    )
    naive = parse_dt("2026-12-01T10:00:00")
    assert naive.tzinfo == timezone.utc  # naive strings treated as UTC
    assert parse_dt(datetime(2026, 1, 1)).tzinfo == timezone.utc
    assert parse_dt("not a date") is None
    assert parse_dt(None) is None and parse_dt(12345) is None


def test_effective_dt_prefers_posted_then_crawled_then_min():
    posted, crawled = _iso(1), _iso(5)
    assert effective_dt({"posted_at": posted, "crawled_at": crawled}) == parse_dt(
        posted
    )
    assert effective_dt({"posted_at": "garbage", "crawled_at": crawled}) == parse_dt(
        crawled
    )
    assert effective_dt({}) == datetime.min.replace(tzinfo=timezone.utc)


def test_effective_dt_sorts_mixed_types_newest_first():
    jobs = [
        {"id": "old", "posted_at": NOW - timedelta(days=20)},
        {"id": "none"},
        {"id": "new", "posted_at": _iso(1)},
    ]
    jobs.sort(key=effective_dt, reverse=True)
    assert [j["id"] for j in jobs] == ["new", "old", "none"]


# ── text_age_days ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "text,days",
    [
        ("Posted 5 weeks ago", 35),
        ("posted 3 days ago", 3),
        ("1 day ago", 1),
        ("30+ days ago", 30),
        ("a week ago", 7),
        ("Posted an month ago", 30),
        ("2 months ago", 60),
        ("PUBLISHED 4 WEEKS AGO", 28),
        ("no date here", None),
        ("posted today", None),
        ("5 hours ago", None),
        ("", None),
    ],
)
def test_text_age_days(text, days):
    assert text_age_days(text) == days


def test_text_age_takes_largest_mention():
    assert text_age_days("Posted 3 days ago. Reposted from 2 weeks ago.") == 14


def test_text_age_only_scans_first_4000_chars():
    assert text_age_days("x" * 4000 + " posted 9 weeks ago") is None


def test_years_old_listing_detected():
    assert text_age_days("posted 2 years ago") == 730
    assert text_age_days("Posted a year ago") == 365


@pytest.mark.parametrize(
    "text",
    [
        "Acme was founded 12 years ago and now serves 400 customers.",
        "We launched our platform 3 years ago.",
        "Established 20 years ago, we are a family firm.",
        "Our team started 6 months ago and is growing fast.",
        "We have been in business since 15 years ago.",
        "Our CTO joined us 4 years ago from a rival.",
    ],
)
def test_company_history_is_not_the_age_of_the_job(text):
    assert text_age_days(text) is None


def test_real_posting_age_still_counts_next_to_company_history():
    text = "Acme was founded 12 years ago. Posted 3 days ago."
    assert text_age_days(text) == 3


# ── job_age_days / is_stale ─────────────────────────────────────────────────


def test_posted_at_wins_over_text():
    job = {"posted_at": _iso(2), "full_text": "posted 8 weeks ago"}
    assert job_age_days(job) == 2


def test_text_fallback_reads_snippet_and_full_text():
    assert job_age_days({"snippet": "Posted 3 weeks ago"}) == 21
    assert job_age_days({"full_text": "Posted 2 days ago"}) == 2
    assert job_age_days({}) is None


@pytest.mark.parametrize(
    "job,stale",
    [
        ({"posted_at": _iso(14)}, False),  # exactly at the cutoff is kept
        ({"posted_at": _iso(15)}, True),
        ({"full_text": "Posted 3 weeks ago"}, True),
        ({"full_text": "Posted 1 week ago"}, False),
        ({"full_text": "no date"}, False),  # unknown age is never dropped
        ({"posted_at": _iso(-1)}, False),  # future date (clock skew) is not stale
    ],
)
def test_is_stale_default_cutoff(monkeypatch, job, stale):
    monkeypatch.setattr(settings, "max_job_age_days", 14)
    assert is_stale(job) is stale


def test_cutoff_follows_setting(monkeypatch):
    monkeypatch.setattr(settings, "max_job_age_days", 30)
    assert not is_stale({"full_text": "Posted 3 weeks ago"})
    assert job_age.settings is settings  # module reads the live settings object
