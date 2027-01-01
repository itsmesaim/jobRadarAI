"""The scheduler never ran in a test. Fake job sources and scorer, fixed clock."""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from config import settings
from services import scheduler

pytestmark = pytest.mark.anyio


@pytest.fixture
def world(mongo_db, monkeypatch):
    calls = {"crawled": [], "rated": []}
    clock = {"now": datetime(2026, 1, 15, 5, 5, tzinfo=timezone.utc)}

    class _Any(type):  # dates read back from Mongo must still count as datetimes
        def __instancecheck__(cls, other):
            return isinstance(other, datetime)

    class Clock(datetime, metaclass=_Any):
        @classmethod
        def now(cls, tz=None):
            return clock["now"]

    async def crawl(user, max_stored=None):
        calls["crawled"].append(user["name"])
        if user["name"] == "Broken":
            raise RuntimeError("source down")
        return {"stored": 0}

    async def nothing(user, max_stored=None):
        return {"stored": 0}

    async def rate(user, top_n=None):
        calls["rated"].append((user["name"], top_n))

    async def quiet(*a, **k):
        return None

    monkeypatch.setattr(scheduler, "datetime", Clock)
    monkeypatch.setattr(scheduler, "crawl_jobs_for_user_jsearch", crawl)
    monkeypatch.setattr(scheduler, "crawl_jobs_for_user_jooble", nothing)
    monkeypatch.setattr(scheduler, "crawl_jobs_for_user_ats_boards", nothing)
    monkeypatch.setattr(scheduler, "rate_all_jobs_for_user", rate)
    monkeypatch.setattr(scheduler.se, "alert_admin", quiet)
    monkeypatch.setattr(settings, "auto_score_top_n", 7)
    return mongo_db, clock, calls


async def _add(db, clock, name, **extra):
    await db.users.insert_one(
        {
            "name": name,
            "cv": {},
            "timezone": "UTC",
            "last_active_at": clock["now"] - timedelta(hours=1),
            **extra,
        }
    )


@pytest.mark.parametrize("hour,runs", [(5, True), (6, False), (17, True)])
async def test_runs_at_five_local_time_only(world, hour, runs):
    db, clock, calls = world
    clock["now"] = clock["now"].replace(hour=hour)
    await _add(db, clock, "Riley")
    await scheduler._auto_crawl_and_rate()
    assert calls["crawled"] == (["Riley"] if runs else [])


async def test_skips_paused_idle_and_just_searched_users(world):
    db, clock, calls = world
    now = clock["now"]
    await _add(db, clock, "Paused", suspended=True)
    await _add(db, clock, "Idle", last_active_at=now - timedelta(days=30))
    await _add(db, clock, "Recent", last_crawl_at=now - timedelta(hours=1))
    await _add(db, clock, "Riley")
    await scheduler._auto_crawl_and_rate()
    assert calls["crawled"] == ["Riley"]
    assert calls["rated"] == [("Riley", 7)]  # only the best few are scored


async def test_one_failing_user_does_not_stop_the_next(world):
    db, clock, calls = world
    await _add(db, clock, "Broken")
    await _add(db, clock, "Riley")
    await scheduler._auto_crawl_and_rate()
    assert calls["crawled"] == ["Broken", "Riley"]
    assert [name for name, _ in calls["rated"]] == ["Riley"]


async def test_bulk_scoring_shows_as_running_until_it_ends(mongo_db, monkeypatch):
    """ "Reset my data" must be refused while "rate all" works."""
    from services import rating

    uid = (await mongo_db.users.insert_one({"email": "r@example.com"})).inserted_id
    seen = []

    async def quota(user):
        seen.append((await mongo_db.users.find_one({"_id": uid}))["tasks"])
        return False, "no credits"

    monkeypatch.setattr(rating, "check_ai_token_quota", quota)
    await rating.rate_all_jobs_for_user({"_id": uid})
    assert "rate_all" in seen[0]
    assert not (await mongo_db.users.find_one({"_id": uid}))["tasks"]


async def test_auto_scoring_off_still_searches_but_scores_nothing(world):
    db, clock, calls = world
    await _add(db, clock, "Riley", auto_score=False)
    await scheduler._auto_crawl_and_rate()
    assert calls["crawled"] == ["Riley"] and calls["rated"] == []


async def test_a_slot_missed_while_a_cycle_ran_is_caught_up(world):
    db, clock, calls = world
    await scheduler._auto_crawl_and_rate()  # 05:05 UTC
    await _add(db, clock, "Azores", timezone="Atlantic/Azores")  # due 06:00 UTC
    clock["now"] = clock["now"].replace(hour=7, minute=20)  # the next free tick
    await scheduler._auto_crawl_and_rate()
    clock["now"] = clock["now"].replace(minute=35)
    await scheduler._auto_crawl_and_rate()
    assert calls["crawled"] == ["Azores"]


async def test_a_late_run_does_not_cost_the_next_one(world, monkeypatch):
    db, clock, calls = world

    async def slow(user, max_stored=None):
        calls["crawled"].append(user["name"])
        clock["now"] = clock["now"].replace(hour=6, minute=15)
        return {"stored": 0}

    monkeypatch.setattr(scheduler, "crawl_jobs_for_user_jsearch", slow)
    await _add(db, clock, "Riley")
    await scheduler._auto_crawl_and_rate()
    clock["now"] = clock["now"].replace(hour=17, minute=0)
    await _add(db, clock, "New", last_crawl_at=clock["now"] - timedelta(hours=2))
    await scheduler._auto_crawl_and_rate()
    assert calls["crawled"] == ["Riley", "Riley"]


async def test_two_sweeps_at_once_run_each_slot_once(world, monkeypatch):
    """The boot sweep was still working when the 15-minute one started."""
    db, clock, calls = world
    second = []

    async def crawl(user, max_stored=None):
        calls["crawled"].append(user["name"])
        if not second:
            second.append(asyncio.ensure_future(scheduler._auto_crawl_and_rate()))
        await asyncio.sleep(0.3 if user["name"] == "A" else 0.01)
        if user["name"] == "Broken":
            raise RuntimeError("source down")
        return {"stored": 0}

    monkeypatch.setattr(scheduler, "crawl_jobs_for_user_jsearch", crawl)
    for name in ("A", "Broken", "C", "D"):
        await _add(db, clock, name)
    await scheduler._auto_crawl_and_rate()
    await second[0]
    assert calls["crawled"] == ["A", "Broken", "C", "D"]
    assert [name for name, _ in calls["rated"]] == ["A", "C", "D"]


@pytest.mark.parametrize(
    "change",
    [
        {"last_crawl_at": datetime(2026, 1, 15, 5, 5, tzinfo=timezone.utc)},
        {"suspended": True},
    ],
)
async def test_a_change_during_the_sweep_is_seen(world, monkeypatch, change):
    """Another process, or the user, searched after this sweep read its list."""
    db, clock, calls = world

    async def crawl(user, max_stored=None):
        calls["crawled"].append(user["name"])
        await db.users.update_one({"name": "B"}, {"$set": change})
        return {"stored": 0}

    monkeypatch.setattr(scheduler, "crawl_jobs_for_user_jsearch", crawl)
    await _add(db, clock, "A")
    await _add(db, clock, "B")
    await scheduler._auto_crawl_and_rate()
    assert calls["crawled"] == ["A"]
    assert not (await db.users.find_one({"name": "B"})).get("tasks")  # lock given back


async def test_a_run_that_started_late_does_not_cost_the_next_one(world):
    db, clock, calls = world
    clock["now"] = clock["now"].replace(hour=4, minute=50)
    await scheduler._auto_crawl_and_rate()
    await _add(db, clock, "Riley")
    for hour, minute in ((6, 40), (17, 0)):  # 10h20 apart, but 12h between the slots
        clock["now"] = clock["now"].replace(hour=hour, minute=minute)
        await scheduler._auto_crawl_and_rate()
    assert calls["crawled"] == ["Riley", "Riley"]


@pytest.mark.parametrize("hour,minute,runs", [(10, 55, True), (11, 5, False)])
async def test_a_slot_is_caught_up_for_six_hours_only(world, hour, minute, runs):
    db, clock, calls = world
    clock["now"] = clock["now"].replace(hour=4, minute=50)
    await scheduler._auto_crawl_and_rate()
    clock["now"] = clock["now"].replace(hour=hour, minute=minute)
    await _add(db, clock, "Riley")
    await scheduler._auto_crawl_and_rate()
    assert calls["crawled"] == (["Riley"] if runs else [])


async def test_a_sweep_cut_off_by_a_restart_is_not_marked_done(world, monkeypatch):
    db, clock, calls = world
    clock["now"] = clock["now"].replace(hour=4, minute=50)
    await scheduler._auto_crawl_and_rate()
    await _add(db, clock, "A")
    await _add(db, clock, "B")
    crawl = scheduler.crawl_jobs_for_user_jsearch

    async def stopped(user, max_stored=None):
        if user["name"] == "B":
            raise asyncio.CancelledError
        return await crawl(user)

    monkeypatch.setattr(scheduler, "crawl_jobs_for_user_jsearch", stopped)
    clock["now"] = clock["now"].replace(hour=5, minute=5)
    with pytest.raises(asyncio.CancelledError):
        await scheduler._auto_crawl_and_rate()
    monkeypatch.setattr(scheduler, "crawl_jobs_for_user_jsearch", crawl)
    clock["now"] = clock["now"].replace(minute=30)
    await scheduler._auto_crawl_and_rate()
    assert calls["crawled"] == ["A", "B"]
