"""The "Reset my data" button and the data export (the export holds everything). Real routes and database."""

import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from config import settings
from core import rate_limit
from core.security import hash_password
from deps import get_current_user
from routes import users
from services import limits, user_time

pytestmark = pytest.mark.anyio

PASSWORD = "correct-horse-1"
HASH = hash_password(PASSWORD)
NOW = datetime.now(timezone.utc)
KEPT = {
    "usage": {"ratings": 3, "searches": 2, "cv_uploads": 1, "last_reset": NOW},
    "credits_topup": {"tokens": 5000, "used": 1200},
    "admin_overrides": {"rating_limit": 9},
    "admin_notes": "paid by bank transfer",
}
MINE = {
    "cv": {"raw_text": "MY-CV-TEXT", "structured": {"name": "Riley"}},
    "cv_embedding": [0.1],
    "primary_role": "MY-ROLE",
    "nationality": "Testland",
    "visa_status": "MY-VISA",
    "markets": [{"country": "Ireland", "active": True}],
    "key_skills": ["Python"],
    "timezone": "Europe/Dublin",
    "about_me": "MY-NOTES",
    "skill_overrides": {"go": "MY-SKILL-NOTE"},
    "cv_latex_template": "MY-TEMPLATE",
    "calibration_notes": "MY-RULES",
    "calibration_rev": 4,
    "ats_boards": ["greenhouse:acme"],
    "rating_provider": "openai",
    "rating_model": "picked-by-me",
}


def _job(owner: str, *people: str, **extra) -> dict:
    """A job owned by `owner`, holding data of every id in `people`."""
    doc = {
        "_id": ObjectId(),
        "crawled_by": owner,
        "url_hash": str(ObjectId()),
        "title": "Backend Developer",
        "jd_embedding": [0.5],
        "ratings": {p: {"score": 8, "comment": f"feedback {p}"} for p in people},
        "job_threads": {p: [{"content": f"chat {p}"}] for p in people},
        "apply_pack_cache": {p: {"pack": f"pack {p}"} for p in people},
        "rating_feedback": {p: {"comment": f"disagreed {p}"} for p in people},
        **extra,
    }
    for p in people:
        doc[f"status_{p}"] = "APPLIED"
        doc[f"status_at_{p}"] = NOW
    return doc


@pytest.fixture
async def world(mongo_db, monkeypatch):
    rate_limit._hits.clear()
    monkeypatch.setattr(settings, "credits_only", False)
    me = {
        "_id": ObjectId(),
        "email": "riley@example.com",
        "name": "Riley",
        "password_hash": HASH,
        "token_version": 1,
        "created_at": NOW,
        **KEPT,
        **MINE,
    }
    other = {
        "_id": ObjectId(),
        "email": "sam@example.com",
        "name": "Sam",
        "password_hash": HASH,
        **KEPT,
        **MINE,
        "about_me": "THEIR-NOTES",
    }
    await mongo_db.users.insert_many([dict(me), dict(other)])
    mine, theirs = str(me["_id"]), str(other["_id"])
    await mongo_db.jobs.insert_many([_job(mine, mine), _job(theirs, theirs)])
    for uid in (mine, theirs):
        await mongo_db.support_messages.insert_one(
            {"user_id": uid, "message": f"help {uid}"}
        )
        await mongo_db.customer_payments.insert_one(
            {"user_id": uid, "paid_usd": 5, "recorded_by": "boss@example.com"}
        )
        await mongo_db.ai_usage_log.insert_one({"user_id": uid, "credits": 7})

    app = FastAPI()
    app.include_router(users.router)

    async def current():  # read fresh, as the real dependency does
        return await mongo_db.users.find_one({"_id": me["_id"]})

    app.dependency_overrides[get_current_user] = current
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield client, mongo_db, mine, theirs


def _reset(client, password=PASSWORD, confirm="RESET"):
    return client.post(
        "/users/data-reset", json={"password": password, "confirm": confirm}
    )


async def _snapshot(db, uid):
    return (
        await db.users.find_one({"_id": ObjectId(uid)}),
        await db.jobs.find({"crawled_by": uid}).to_list(None),
        await db.support_messages.find({"user_id": uid}).to_list(None),
        await db.customer_payments.find({"user_id": uid}).to_list(None),
        await db.ai_usage_log.find({"user_id": uid}).to_list(None),
    )


async def _user(db, uid):
    return await db.users.find_one({"_id": ObjectId(uid)})


async def test_reset_removes_my_data_and_keeps_the_account_and_the_books(world):
    client, db, mine, _ = world
    before = await _snapshot(db, mine)
    r = await _reset(client)
    assert r.status_code == 200, r.text
    assert r.json() == {"jobs_deleted": 1}
    user, jobs, *books = await _snapshot(db, mine)
    assert jobs == []  # the applied one too
    gone = set(MINE) - {"calibration_rev", "timezone"}
    assert not gone & set(user), gone & set(user)
    assert user["timezone"] == "Europe/Dublin"
    assert (
        user["calibration_rev"] == 5
    )  # a rule rebuild still running cannot write back
    for key in ("email", "name", "password_hash", "token_version", "created_at"):
        assert user[key] == before[0][key], key
    for key in ("credits_topup", "admin_overrides", "admin_notes"):
        assert user[key] == KEPT[key], key
    assert user["usage"]["ratings"] == 3 and user["usage"]["cv_uploads"] == 1
    assert books == list(before[2:])


async def test_another_users_data_is_untouched(world):
    client, db, _, theirs = world
    before = await _snapshot(db, theirs)
    assert (await _reset(client)).status_code == 200
    assert await _snapshot(db, theirs) == before


async def test_a_shared_job_loses_only_my_data(world):
    client, db, mine, theirs = world
    owned_by_me = _job(mine, mine, theirs, **{f"emailed_{mine}": NOW})
    owned_by_them = _job(theirs, mine, theirs, **{f"closed_{mine}_at": NOW})
    await db.jobs.insert_many([owned_by_me, owned_by_them])
    assert (await _reset(client)).status_code == 200
    for job_id in (owned_by_me["_id"], owned_by_them["_id"]):
        job = await db.jobs.find_one({"_id": job_id})
        assert mine not in str(job), job
        assert job["crawled_by"] == theirs
        assert job["ratings"][theirs]["score"] == 8
        assert job["job_threads"][theirs] and job["apply_pack_cache"][theirs]
        assert job[f"status_{theirs}"] == "APPLIED"


async def test_a_shared_job_is_kept_when_the_other_user_has_their_own_copy(world):
    client, db, mine, theirs = world
    await db.jobs.create_index([("crawled_by", 1), ("url_hash", 1)], unique=True)
    await db.jobs.insert_one(_job(theirs, theirs, url_hash="same"))
    shared = _job(mine, mine, theirs, url_hash="same")
    await db.jobs.insert_one(shared)
    assert (await _reset(client)).status_code == 200
    job = await db.jobs.find_one({"_id": shared["_id"]})
    assert mine not in str(job) and job["ratings"][theirs]
    assert job["crawled_by"]  # start-up deletes jobs with no owner


@pytest.mark.parametrize(
    "password,confirm", [("wrong", "RESET"), (PASSWORD, "reset"), (PASSWORD, "")]
)
async def test_needs_the_password_and_the_word(world, password, confirm):
    client, db, mine, _ = world
    before = await _snapshot(db, mine)
    assert (await _reset(client, password, confirm)).status_code == 400
    assert await _snapshot(db, mine) == before


async def test_an_account_with_no_password_is_told_to_set_one(world):
    client, db, mine, _ = world
    await db.users.update_one(
        {"_id": ObjectId(mine)}, {"$unset": {"password_hash": ""}}
    )
    r = await _reset(client)
    assert r.status_code == 400 and "Forgot password" in r.json()["detail"]
    assert (await _user(db, mine))["cv"]


async def test_once_in_24_hours(world):
    client, db, mine, _ = world
    assert (await _reset(client)).status_code == 200
    r = await _reset(client)
    assert r.status_code == 429 and "24 hours" in r.json()["detail"]
    await db.users.update_one(
        {"_id": ObjectId(mine)},
        {"$set": {"data_reset_at": NOW - timedelta(hours=25)}},
    )
    assert (await _reset(client)).status_code == 200


RUNNING = ("search", "one rating", "bulk rating", "cv reading", "any model call")


def _running(what: str) -> dict:
    """Built when the test runs: a time taken at file load is old by then."""
    now = datetime.now(timezone.utc)
    hold = {"id": "h", "until": time.time() + 60}
    return {
        "search": {"tasks.crawl": now},
        "one rating": {"tasks.rate_abc": now},
        "bulk rating": {"tasks.rate_all": now},
        "cv reading": {"tasks.cv_upload": now},
        "any model call": {"credit_holds": [hold]},
    }[what]


@pytest.mark.parametrize("what", [*RUNNING, "pack"])
async def test_refused_while_something_is_running(world, what):
    client, db, mine, _ = world
    if what == "pack":
        await db.jobs.update_one(
            {"crawled_by": mine},
            {"$set": {f"apply_pack_generating.{mine}": datetime.now(timezone.utc)}},
        )
    else:
        await db.users.update_one({"_id": ObjectId(mine)}, {"$set": _running(what)})
    r = await _reset(client)
    assert r.status_code == 409 and "running" in r.json()["detail"]
    assert (await _user(db, mine))["cv"] and await db.jobs.find_one(
        {"crawled_by": mine}
    )


async def test_a_task_that_died_long_ago_does_not_block(world):
    client, db, mine, _ = world
    old = NOW - timedelta(hours=1)
    await db.users.update_one(
        {"_id": ObjectId(mine)},
        {"$set": {"tasks.crawl": old, "credit_holds": [{"id": "h", "until": 0}]}},
    )
    await db.jobs.update_one(
        {"crawled_by": mine}, {"$set": {f"apply_pack_generating.{mine}": old}}
    )
    assert (await _reset(client)).status_code == 200


async def test_deleted_jobs_do_not_give_ratings_back(world):
    client, db, mine, _ = world
    await db.users.update_one({"_id": ObjectId(mine)}, {"$set": {"usage.ratings": 0}})
    await db.jobs.update_one(
        {"crawled_by": mine},
        {"$set": {f"ratings.{mine}": {"rated_at": NOW, "verdict": "Good fit"}}},
    )
    before = await limits.get_remaining_ratings(await _user(db, mine))
    await db.users.update_one({"_id": ObjectId(mine)}, {"$set": {"usage.ratings": 0}})
    assert (await _reset(client)).status_code == 200
    assert await limits.get_remaining_ratings(await _user(db, mine)) == before == 8


async def test_a_reset_account_looks_like_a_new_one(world):
    client, db, mine, _ = world
    assert (await _reset(client)).status_code == 200
    reset = (await client.get("/users/preferences")).json()
    summary = (await client.get("/users/data-summary")).json()
    await db.users.replace_one(
        {"_id": ObjectId(mine)},
        {"email": "riley@example.com", "name": "Riley", "timezone": MINE["timezone"]},
    )
    assert reset == (await client.get("/users/preferences")).json()
    assert summary["cv"] is None and summary["jobs"]["total"] == 0
    assert summary["skill_overrides_count"] == 0


async def test_an_admin_assigned_model_stays(world):
    client, db, mine, _ = world
    await db.users.update_one(
        {"_id": ObjectId(mine)}, {"$set": {"rating_model_assigned": True}}
    )
    assert (await _reset(client)).status_code == 200
    user = await _user(db, mine)
    assert (user["rating_provider"], user["rating_model"]) == ("openai", "picked-by-me")


async def test_export_holds_everything_of_mine_and_nothing_of_theirs(world):
    client, db, mine, theirs = world
    await db.jobs.insert_one(_job(mine, mine, theirs))
    await db.jobs.insert_many(
        [{"crawled_by": mine, "url_hash": f"n{i}"} for i in range(2000)]
    )
    await db.users.update_one(
        {"_id": ObjectId(mine)}, {"$set": {"mfa": {"secret_enc": "MFA-SECRET"}}}
    )
    r = await client.get("/users/data-export")
    assert r.status_code == 200
    assert len(r.json()["jobs"]) == 2002
    for mine_text in (
        "Testland",
        "MY-VISA",
        "MY-TEMPLATE",
        "MY-RULES",
        "MY-NOTES",
        "Europe/Dublin",
        "greenhouse:acme",
        f"pack {mine}",
        f"chat {mine}",
        f"feedback {mine}",
        f"help {mine}",
    ):
        assert mine_text in r.text, mine_text
    assert r.json()["payments"][0]["paid_usd"] == 5 and r.json()["ai_usage"]
    for leak in (
        theirs,
        "THEIR-NOTES",
        HASH,
        "MFA-SECRET",
        "boss@example.com",
        "embedding",
        "paid by bank transfer",  # admin notes are not the user's
        "admin_notes",
    ):
        assert leak not in r.text, leak


async def test_reminders_that_were_off_stay_off(world):
    client, db, mine, _ = world
    await db.users.update_one(
        {"_id": ObjectId(mine)}, {"$set": {"email_reminders_enabled": False}}
    )
    assert (await _reset(client)).status_code == 200
    assert (await _user(db, mine))["email_reminders_enabled"] is False
    prefs = (await client.get("/users/preferences")).json()
    assert prefs["email_reminders_enabled"] is False


async def test_no_new_daily_allowance_from_a_reset_in_kolkata(world, monkeypatch):
    """06:30 in Kolkata. The day's ratings were used at 01:30, which is still
    yesterday in UTC: without the time zone the reset account would get them again."""
    client, db, mine, _ = world
    clock = datetime(2026, 3, 11, 1, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(
        user_time, "datetime", SimpleNamespace(now=lambda tz=None: clock)
    )
    used = datetime(2026, 3, 10, 20, 0, tzinfo=timezone.utc)
    await db.users.update_one(
        {"_id": ObjectId(mine)},
        {
            "$set": {
                "timezone": "Asia/Kolkata",
                "usage.ratings": 9,  # all of the limit
                "usage.last_reset": used,
            }
        },
    )
    assert await limits.get_remaining_ratings(await _user(db, mine)) == 0
    assert (await _reset(client)).status_code == 200
    assert await limits.get_remaining_ratings(await _user(db, mine)) == 0
    assert (await _user(db, mine))["usage"]["ratings"] == 9


def _feedback_only(owner: str, other: str) -> dict:
    """One record, two users: the other person has nothing on it but feedback."""
    doc = _job(owner, owner)
    doc["rating_feedback"][other] = {"comment": f"disagreed {other}"}
    return doc


async def test_reset_takes_only_my_rating_feedback(world):
    client, db, mine, theirs = world
    job = _feedback_only(mine, theirs)
    await db.jobs.insert_one(job)
    assert (await _reset(client)).status_code == 200
    left = await db.jobs.find_one({"_id": job["_id"]})
    assert left, "a record another user left feedback on was deleted"
    assert left["rating_feedback"] == {theirs: {"comment": f"disagreed {theirs}"}}
    assert mine not in str(left)


async def test_export_holds_only_my_rating_feedback(world):
    client, db, mine, theirs = world
    await db.jobs.insert_one(_feedback_only(mine, theirs))
    r = await client.get("/users/data-export")
    assert f"disagreed {mine}" in r.text
    assert f"disagreed {theirs}" not in r.text and theirs not in r.text


async def test_a_reset_does_not_make_a_finished_scheduled_search_due_again(world):
    client, db, mine, _ = world
    done = {
        "last_crawl_at": NOW.replace(microsecond=0),
        "auto_crawl": {
            "slot": NOW.replace(microsecond=0),
            "at": NOW.replace(microsecond=0),
        },
    }
    await db.users.update_one({"_id": ObjectId(mine)}, {"$set": done})
    before = await _user(db, mine)
    assert (await _reset(client)).status_code == 200
    after = await _user(db, mine)
    assert {k: after.get(k) for k in done} == {k: before[k] for k in done}
