"""Monthly cap on real JSearch calls (the free plan allows 200 a month; ours stops at 180)."""

import asyncio
from datetime import datetime, timezone

import pytest

from config import settings
from services import api_quota
from services import jsearch_crawler as js
from tests.test_jsearch_search import (
    FakeJSearch,
    _user,
    key,
)  # noqa: F401  (key is a fixture)

DEC = datetime(2026, 12, 15, tzinfo=timezone.utc)
JAN = datetime(2027, 1, 2, tzinfo=timezone.utc)


@pytest.mark.anyio
async def test_reserve_counts_up_to_the_cap_and_then_refuses(mongo_db):
    assert [await api_quota.reserve("jsearch", 3, DEC) for _ in range(5)] == [
        True,
        True,
        True,
        False,
        False,
    ]
    used = await api_quota.usage("jsearch", 3, DEC)
    assert used == {"month": "2026-12", "used": 3, "cap": 3, "remaining": 0}


@pytest.mark.anyio
async def test_a_new_month_starts_a_fresh_count(mongo_db):
    for _ in range(2):
        await api_quota.reserve("jsearch", 2, DEC)
    assert not await api_quota.reserve("jsearch", 2, DEC)
    assert await api_quota.reserve("jsearch", 2, JAN)
    assert (await api_quota.usage("jsearch", 2, JAN))["used"] == 1
    assert (await api_quota.usage("jsearch", 2, DEC))["used"] == 2


@pytest.mark.anyio
async def test_parallel_searches_can_never_pass_the_cap(mongo_db):
    results = await asyncio.gather(
        *[api_quota.reserve("jsearch", 5, DEC) for _ in range(30)]
    )
    assert sum(results) == 5
    assert (await api_quota.usage("jsearch", 5, DEC))["used"] == 5


@pytest.mark.anyio
async def test_a_zero_cap_turns_the_source_off(mongo_db):
    assert not await api_quota.reserve("jsearch", 0, DEC)


@pytest.mark.anyio
async def test_the_crawler_stops_calling_at_the_cap_and_says_so_in_the_log(
    mongo_db,
    monkeypatch,
    key,
    capsys,  # noqa: F811
):
    monkeypatch.setattr(settings, "jsearch_monthly_cap", 2)
    fake = FakeJSearch(monkeypatch, jobs=[])
    user = await _user(mongo_db, preferred_locations=["Dublin", "Berlin", "London"])
    out = await js.crawl_jobs_for_user_jsearch(user)
    assert len(fake.requests) == 2  # three locations planned, two real requests allowed
    assert out["errors"] == []  # our own budget is not an error to show a user
    assert "monthly request cap reached" in capsys.readouterr().out
    assert (await api_quota.usage("jsearch", 2))["remaining"] == 0

    again = await js.crawl_jobs_for_user_jsearch(
        user
    )  # the third place was never cached
    assert len(fake.requests) == 2 and again["errors"] == []


@pytest.mark.anyio
async def test_cached_answers_cost_no_call(mongo_db, monkeypatch, key):  # noqa: F811
    monkeypatch.setattr(settings, "jsearch_monthly_cap", 50)
    monkeypatch.setattr(settings, "extra_calls_per_source", 0)
    fake = FakeJSearch(monkeypatch, jobs=[])
    user = await _user(mongo_db)
    await js.crawl_jobs_for_user_jsearch(user)
    await js.crawl_jobs_for_user_jsearch(user)  # same query: served from the cache
    assert len(fake.requests) == 1
    assert (await api_quota.usage("jsearch", 50))["used"] == 1


@pytest.mark.anyio
async def test_a_failed_call_still_counts_because_the_provider_counted_it(
    mongo_db,
    monkeypatch,
    key,  # noqa: F811
):
    monkeypatch.setattr(settings, "jsearch_monthly_cap", 50)
    monkeypatch.setattr(settings, "extra_calls_per_source", 0)
    FakeJSearch(monkeypatch, status=500, body="boom")
    await js.crawl_jobs_for_user_jsearch(await _user(mongo_db))
    assert (await api_quota.usage("jsearch", 50))["used"] == 1


@pytest.mark.anyio
async def test_admin_health_report_shows_the_calls_left(mongo_db, monkeypatch):
    from tests.test_admin_models import _client

    monkeypatch.setattr(settings, "admin_email", "admin@example.com")
    monkeypatch.setattr(settings, "jsearch_monthly_cap", 180)
    for _ in range(7):
        await api_quota.reserve("jsearch", 180)
    async with _client("admin@example.com") as c:
        body = (await c.get("/adm/health-report")).json()
    q = body["jsearch_quota"]
    assert (q["used"], q["cap"], q["remaining"]) == (7, 180, 173)
    assert "jsearch" in body["job_sources"]
    assert "test-key" not in str(body)
