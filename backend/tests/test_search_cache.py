"""Shared search cache: same source + term + location is fetched once, reused."""

import asyncio
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from bson import ObjectId

from config import settings
from services import jobsapi_indeed_crawler, jooble_crawler
from services import search_cache as sc


@pytest.mark.anyio
async def test_second_call_is_a_hit_and_key_is_normalised(mongo_db):
    calls = []

    async def fetch():
        calls.append(1)
        return {"jobs": [1]}

    a = await sc.cached_fetch("jooble", ("Data  Analyst", "Dublin"), fetch, 3600)
    b = await sc.cached_fetch("jooble", (" data analyst ", "dublin"), fetch, 3600)
    assert a == b == {"jobs": [1]} and len(calls) == 1


@pytest.mark.anyio
async def test_sources_do_not_share_entries(mongo_db):
    n = []

    async def fetch():
        n.append(1)
        return {}

    await sc.cached_fetch("jooble", ("x", "y"), fetch, 3600)
    await sc.cached_fetch("indeed", ("x", "y"), fetch, 3600)
    assert len(n) == 2


@pytest.mark.anyio
async def test_stale_entry_is_refetched_by_max_age(mongo_db):
    n = []

    async def fetch():
        n.append(1)
        return {"v": len(n)}

    await sc.cached_fetch("jooble", ("t", "l"), fetch, 3600)
    await mongo_db.search_cache.update_many(
        {}, {"$set": {"fetched_at": datetime.now(timezone.utc) - timedelta(hours=2)}}
    )
    assert (await sc.cached_fetch("jooble", ("t", "l"), fetch, 3600)) == {"v": 2}
    # a longer max age accepts the same old entry
    await mongo_db.search_cache.update_many(
        {}, {"$set": {"fetched_at": datetime.now(timezone.utc) - timedelta(hours=2)}}
    )
    assert (await sc.cached_fetch("jooble", ("t", "l"), fetch, 6 * 3600)) == {"v": 2}


@pytest.mark.anyio
async def test_errors_are_never_cached(mongo_db):
    n = []

    async def fetch():
        n.append(1)
        if len(n) == 1:
            raise RuntimeError("429")
        return {"ok": 1}

    with pytest.raises(RuntimeError):
        await sc.cached_fetch("jooble", ("t", "l"), fetch, 3600)
    assert await sc.cached_fetch("jooble", ("t", "l"), fetch, 3600) == {"ok": 1}
    assert len(n) == 2


@pytest.mark.anyio
async def test_concurrent_callers_share_one_fetch(mongo_db):
    n, gate = [], asyncio.Event()

    async def fetch():
        n.append(1)
        await gate.wait()
        return {"v": 1}

    tasks = [
        asyncio.create_task(sc.cached_fetch("jooble", ("t", "l"), fetch, 3600))
        for _ in range(5)
    ]
    await asyncio.sleep(0.2)
    gate.set()
    assert [await t for t in tasks] == [{"v": 1}] * 5 and len(n) == 1


@pytest.mark.anyio
async def test_concurrent_error_reaches_all_waiters_and_clears(mongo_db):
    n, gate = [], asyncio.Event()

    async def fetch():
        n.append(1)
        await gate.wait()
        raise RuntimeError("boom")

    tasks = [
        asyncio.create_task(sc.cached_fetch("jooble", ("t", "l"), fetch, 3600))
        for _ in range(3)
    ]
    await asyncio.sleep(0.2)
    gate.set()
    for t in tasks:
        with pytest.raises(RuntimeError):
            await t
    assert len(n) == 1 and sc._inflight == {}


@pytest.mark.anyio
async def test_stats_count_hits_and_misses(mongo_db):
    sc.stats.update(hits=0, misses=0)

    async def fetch():
        return {}

    await sc.cached_fetch("jooble", ("a", "b"), fetch, 3600)
    await sc.cached_fetch("jooble", ("a", "b"), fetch, 3600)
    assert sc.stats == {"hits": 1, "misses": 1}


# ── crawlers: two users with the same search hit the API once ────────────────
def _client(calls):
    class C:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def _go(self, *a, **k):
            calls.append(1)
            return httpx.Response(
                200,
                json={"jobs": [], "data": []},
                request=httpx.Request("GET", "http://x"),
            )

        post = get = _go

    return C


@pytest.mark.anyio
async def test_two_users_same_search_one_api_call_each_source(mongo_db, monkeypatch):
    real = asyncio.sleep

    async def fast(_):
        await real(0)

    monkeypatch.setattr(asyncio, "sleep", fast)
    monkeypatch.setattr(settings, "jooble_api_key", "k")
    monkeypatch.setattr(settings, "jobsapi_key", "k")
    calls = []
    monkeypatch.setattr(jooble_crawler.httpx, "AsyncClient", _client(calls))
    monkeypatch.setattr(jobsapi_indeed_crawler.httpx, "AsyncClient", _client(calls))
    users = []
    for i in range(2):
        u = {
            "_id": ObjectId(),
            "email": f"u{i}@example.com",
            "primary_role": "Data Analyst",
            "key_skills": ["SQL"],
            "preferred_locations": ["Dublin, Ireland"],
        }
        await mongo_db.users.insert_one(u)
        users.append(u)
    for u in users:
        await jooble_crawler.crawl_jobs_for_user_jooble(u)
        await jobsapi_indeed_crawler.crawl_jobs_for_user_jobsapi(u)
    # 2 terms ("Data Analyst", "Data Analyst SQL") x 1 location x 2 sources, once
    assert len(calls) == 4
