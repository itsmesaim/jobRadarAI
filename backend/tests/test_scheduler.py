"""AUDIT T8: the scheduler never ran in a test. Fake job sources and scorer, fixed clock."""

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
    """F1: "Reset my data" must be refused while "rate all" works."""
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
