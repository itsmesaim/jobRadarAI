"""Job ageing: age from the posted date (else the date added), an Old tag, an Old jobs view,
follow-up prompts, and one rule for what "Score the rest" counts, prices and rates.
Nothing is deleted and nothing old comes back as new."""

from datetime import datetime, timedelta, timezone

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from deps import get_current_user
from routes import jobs as jobs_routes
from services.job_age import (
    age_bucket,
    age_prefs,
    is_engaged,
    listing_age,
    needs_followup,
)

NOW = datetime(2026, 12, 26, 12, tzinfo=timezone.utc)
UID = "u1"


def _ago(days):
    return NOW - timedelta(days=days)


def _job(**kw):
    return {"crawled_at": _ago(3), **kw}


# ── listing_age ─────────────────────────────────────────────────────────────


def test_age_from_the_posted_date_when_there_is_one():
    assert listing_age(_job(posted_at=_ago(5).isoformat()), NOW) == (5, "posted")


def test_age_from_the_date_added_when_the_source_gave_no_date():
    assert listing_age(_job(crawled_at=_ago(12)), NOW) == (12, "added")
    assert listing_age(_job(posted_at=None, crawled_at=_ago(12)), NOW) == (12, "added")


def test_posted_date_can_be_text_or_a_datetime():
    assert listing_age({"posted_at": _ago(4)}, NOW) == (4, "posted")
    assert listing_age(
        {"posted_at": _ago(4).isoformat().replace("+00:00", "Z")}, NOW
    ) == (4, "posted")


def test_an_unreadable_posted_date_falls_back_to_the_date_added():
    assert listing_age(_job(posted_at="soon", crawled_at=_ago(9)), NOW) == (9, "added")


def test_text_in_the_description_is_not_used():
    j = _job(crawled_at=_ago(2), full_text="Posted 5 weeks ago")
    assert listing_age(j, NOW) == (2, "added")


def test_a_future_date_is_today_and_no_date_at_all_is_today():
    assert (
        listing_age({"posted_at": (NOW + timedelta(days=3)).isoformat()}, NOW)[0] == 0
    )
    assert listing_age({}, NOW) == (0, "added")


# ── buckets ─────────────────────────────────────────────────────────────────

P = {"tag": 10, "old": 30, "followup": 14, "saved": 7}


def _bucket(days, **kw):
    return age_bucket(
        _job(posted_at=_ago(days).isoformat(), **kw), UID, prefs=P, now=NOW
    )


@pytest.mark.parametrize(
    "days,expect",
    [
        (0, "fresh"),
        (9, "fresh"),
        (10, "aging"),
        (29, "aging"),
        (30, "old"),
        (200, "old"),
    ],
)
def test_an_untouched_job_is_tagged_at_10_days_and_old_at_30(days, expect):
    assert _bucket(days) == expect
    assert _bucket(days, **{f"status_{UID}": "NEW"}) == expect


def test_a_saved_job_never_ages_out():
    assert _bucket(45, **{f"status_{UID}": "SAVED"}) == "fresh"


def test_applied_and_later_are_never_hidden():
    for st in (
        "APPLIED",
        "INTERVIEWING",
        "OFFER",
        "REJECTED",
        "FOLLOWUP",
        "HALF_APPLIED",
    ):
        assert _bucket(200, **{f"status_{UID}": st}) == "fresh"


def test_a_job_you_chatted_about_or_built_a_pack_for_is_engaged():
    assert is_engaged({"job_threads": {UID: [{"role": "user"}]}}, UID)
    assert is_engaged({"apply_pack_cache": {UID: {"pack": {}}}}, UID)
    assert not is_engaged({"job_threads": {UID: []}}, UID)
    assert _bucket(40, job_threads={UID: [{"role": "user"}]}) == "fresh"
    assert _bucket(40, apply_pack_cache={UID: {"pack": {}}}) == "fresh"


def test_someone_elses_chat_does_not_count():
    assert not is_engaged({"job_threads": {"other": [{"role": "user"}]}}, UID)


def test_thresholds_come_from_the_users_settings():
    user = {"job_tag_days": 3, "job_old_days": 6}
    p = age_prefs(user)
    assert (p["tag"], p["old"], p["followup"], p["saved"]) == (3, 6, 14, 7)
    j = _job(posted_at=_ago(4).isoformat())
    assert age_bucket(j, UID, prefs=p, now=NOW) == "aging"


def test_defaults_when_nothing_is_saved():
    p = age_prefs({})
    assert (p["tag"], p["old"], p["followup"], p["saved"]) == (10, 30, 14, 7)


# ── follow-up ───────────────────────────────────────────────────────────────


def _fu(status, days, prefs=P):
    j = {
        "crawled_at": _ago(100),
        f"status_{UID}": status,
        f"status_at_{UID}": _ago(days),
    }
    return needs_followup(j, UID, prefs=prefs, now=NOW)


@pytest.mark.parametrize("status", ["APPLIED", "INTERVIEWING", "FOLLOWUP"])
def test_waiting_statuses_prompt_after_14_days(status):
    assert not _fu(status, 13)
    assert _fu(status, 14)


@pytest.mark.parametrize("status", ["SAVED", "HALF_APPLIED"])
def test_saved_and_half_applied_keep_7_days(status):
    assert not _fu(status, 6)
    assert _fu(status, 7)


def test_offer_rejected_and_new_never_prompt():
    for st in ("OFFER", "REJECTED", "NEW", None):
        assert not _fu(st, 90)


def test_a_status_change_resets_the_clock():
    j = {
        f"status_{UID}": "APPLIED",
        f"status_at_{UID}": _ago(1),
        "crawled_at": _ago(90),
    }
    assert not needs_followup(j, UID, prefs=P, now=NOW)


def test_a_missing_status_date_falls_back_to_the_date_added():
    j = {f"status_{UID}": "APPLIED", "crawled_at": _ago(20)}
    assert needs_followup(j, UID, prefs=P, now=NOW)


def test_the_follow_up_days_are_editable_and_do_not_move_saved():
    p = {**P, "followup": 21}
    assert not _fu("APPLIED", 20, prefs=p) and _fu("APPLIED", 21, prefs=p)
    assert _fu("SAVED", 7, prefs=p)


# ── list, Old jobs view, counts, "Score the rest" ───────────────────────────
def _now():
    return datetime.now(timezone.utc)


@pytest.fixture
async def env(mongo_db):
    user = {"_id": ObjectId(), "email": "age@example.com", "name": "A", "cv": {"x": 1}}
    await mongo_db.users.insert_one(user)
    uid = str(user["_id"])

    async def current_user():
        return await mongo_db.users.find_one({"_id": user["_id"]})

    app = FastAPI()
    app.include_router(jobs_routes.router)
    from routes import crawler as crawler_routes

    app.include_router(crawler_routes.router)
    app.dependency_overrides[get_current_user] = current_user
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        yield c, mongo_db, uid


async def _add(db, uid, title, days, **kw):
    when = _now() - timedelta(days=days)
    doc = {
        "crawled_by": uid,
        "title": title,
        "company": title,
        "url": f"https://x.test/{title}",
        "full_text": "x" * 300,
        "crawled_at": when,
        "posted_at": when.isoformat(),
        **kw,
    }
    await db.jobs.insert_one(doc)


async def _titles_for(c, **params):
    r = await c.get("/jobs", params=params)
    assert r.status_code == 200, r.text
    return {j["title"] for j in r.json()["jobs"]}


@pytest.mark.anyio
async def test_old_untouched_jobs_leave_the_main_list_and_fill_old_jobs(env):
    c, db, uid = env
    await _add(db, uid, "fresh", 2)
    await _add(db, uid, "tagged", 12)
    await _add(db, uid, "old", 40)
    await _add(db, uid, "old-saved", 40, **{f"status_{uid}": "SAVED"})
    await _add(db, uid, "old-applied", 90, **{f"status_{uid}": "APPLIED"})
    assert await _titles_for(c) == {"fresh", "tagged", "old-saved", "old-applied"}
    assert await _titles_for(c, age="old") == {"old"}
    assert await _titles_for(c, age="all") == {
        "fresh",
        "tagged",
        "old",
        "old-saved",
        "old-applied",
    }
    assert await db.jobs.count_documents({"crawled_by": uid}) == 5  # nothing deleted


@pytest.mark.anyio
async def test_each_card_says_how_old_it_is_and_on_what_basis(env):
    c, db, uid = env
    await _add(db, uid, "posted", 12)
    await _add(db, uid, "added", 12, posted_at=None)
    r = (await c.get("/jobs", params={"age": "all"})).json()["jobs"]
    by = {j["title"]: j for j in r}
    assert (
        by["posted"]["age_days"],
        by["posted"]["age_basis"],
        by["posted"]["age_bucket"],
    ) == (12, "posted", "aging")
    assert (by["added"]["age_days"], by["added"]["age_basis"]) == (12, "added")


@pytest.mark.anyio
async def test_follow_up_flag_on_the_card(env):
    c, db, uid = env
    await _add(
        db,
        uid,
        "waiting",
        60,
        **{f"status_{uid}": "APPLIED", f"status_at_{uid}": _now() - timedelta(days=15)},
    )
    await _add(
        db,
        uid,
        "recent",
        60,
        **{f"status_{uid}": "APPLIED", f"status_at_{uid}": _now() - timedelta(days=2)},
    )
    jobs = {j["title"]: j for j in (await c.get("/jobs")).json()["jobs"]}
    assert jobs["waiting"]["needs_followup"] is True
    assert jobs["recent"]["needs_followup"] is False


@pytest.mark.anyio
async def test_thresholds_in_settings_change_what_is_old(env):
    c, db, uid = env
    await db.users.update_one(
        {"_id": ObjectId(uid)}, {"$set": {"job_tag_days": 2, "job_old_days": 5}}
    )
    await _add(db, uid, "six-days", 6)
    assert await _titles_for(c) == set()
    assert await _titles_for(c, age="old") == {"six-days"}


@pytest.mark.anyio
async def test_old_jobs_new_badge_counts_only_what_arrived_since_you_looked(env):
    c, db, uid = env
    await _add(db, uid, "old-a", 50)
    await _add(db, uid, "old-b", 60)
    body = (await c.get("/jobs")).json()
    assert (body["old_total"], body["old_new"]) == (2, 2)
    assert (await c.post("/jobs/old/seen")).status_code == 200
    body = (await c.get("/jobs")).json()
    assert (body["old_total"], body["old_new"]) == (2, 0)
    await _add(
        db, uid, "old-c", 45, crawled_at=_now()
    )  # a later crawl found one more, already old
    body = (await c.get("/jobs")).json()
    assert (body["old_total"], body["old_new"]) == (3, 1)


@pytest.mark.anyio
async def test_an_old_job_is_not_stored_again_by_the_next_crawl(env):
    from services.job_dedup import content_fingerprint, hash_url, insert_job_if_new

    c, db, uid = env
    await _add(db, uid, "old", 90)
    doc = {
        "crawled_by": uid,
        "title": "old",
        "company": "old",
        "location": "",
        "url": "https://x.test/old",
        "url_hash": hash_url("https://x.test/old"),
        "content_fingerprint": content_fingerprint("old", "old", ""),
        "full_text": "x" * 300,
    }
    await db.jobs.update_one(
        {"title": "old"},
        {
            "$set": {
                "url_hash": doc["url_hash"],
                "content_fingerprint": doc["content_fingerprint"],
            }
        },
    )
    assert await insert_job_if_new(db, doc) is False
    assert await db.jobs.count_documents({"crawled_by": uid}) == 1


@pytest.mark.anyio
async def test_count_price_and_queue_use_one_rule(env, monkeypatch):
    from routes import crawler as crawler_routes
    from services import rating

    c, db, uid = env
    await _add(db, uid, "five-days", 5)
    await _add(db, uid, "twenty-days", 20)  # 15 to 30 days: still rateable (option 1)
    await _add(db, uid, "forty-days", 40)
    await _add(db, uid, "forty-saved", 40, **{f"status_{uid}": "SAVED"})
    await _add(db, uid, "hidden", 2, **{f"hidden_{uid}": True})

    async def per_job(user, jobs):
        return 3 * jobs

    monkeypatch.setattr(crawler_routes, "_score_rest_credits", per_job)
    status = (await c.get("/crawler/status")).json()

    user = await db.users.find_one({"_id": ObjectId(uid)})
    queue = await rating.rateable_jobs(db, user)
    titles = {j["title"] for j in queue}
    assert titles == {"five-days", "twenty-days", "forty-saved"}
    assert status["unrated_count"] == len(queue) == 3
    assert status["score_rest_credits"] == 9


@pytest.mark.anyio
async def test_rate_all_sends_only_those_jobs_to_the_model(env, monkeypatch):
    from services import rating as rating_mod

    c, db, uid = env
    await _add(db, uid, "five-days", 5)
    await _add(db, uid, "forty-days", 40)
    rated = []

    async def rate(job, user):
        rated.append(job["title"])
        return {"score": 6, "verdict": "fine", "matched_strengths": [], "gaps": []}

    async def cv_emb(user):
        return None

    async def ok_q(user):
        return True, ""

    async def ok_inc(user, jobs_to_rate=1):
        return True, "", 1

    async def rem(user):
        return 99

    monkeypatch.setattr(rating_mod, "rate_job_for_user", rate)
    monkeypatch.setattr(rating_mod, "_get_cv_embedding", cv_emb)
    monkeypatch.setattr(rating_mod, "check_ai_token_quota", ok_q)
    monkeypatch.setattr(rating_mod, "check_and_increment_rating", ok_inc)
    monkeypatch.setattr(rating_mod, "get_remaining_ratings", rem)
    user = await db.users.find_one({"_id": ObjectId(uid)})
    await rating_mod.rate_all_jobs_for_user(user)
    assert rated == ["five-days"]


# ── settings ────────────────────────────────────────────────────────────────
@pytest.mark.anyio
async def test_settings_save_and_validate_the_three_thresholds(env):
    from routes import users as users_routes

    c, db, uid = env
    app = c._transport.app
    app.include_router(users_routes.router)
    ok = await c.patch(
        "/users/preferences",
        json={"job_tag_days": 5, "job_old_days": 20, "followup_days": 21},
    )
    assert ok.status_code == 200, ok.text
    got = (await c.get("/users/preferences")).json()
    assert (got["job_tag_days"], got["job_old_days"], got["followup_days"]) == (
        5,
        20,
        21,
    )
    bad = await c.patch(
        "/users/preferences", json={"job_tag_days": 30, "job_old_days": 10}
    )
    assert bad.status_code == 422
    bad = await c.patch("/users/preferences", json={"job_old_days": 0})
    assert bad.status_code == 422
    bad = await c.patch("/users/preferences", json={"job_tag_days": 20})  # old stays 20
    assert bad.status_code == 422
    defaults = await db.users.find_one({"_id": ObjectId(uid)})
    assert defaults["job_old_days"] == 20  # the rejected saves changed nothing


@pytest.mark.anyio
async def test_defaults_are_shown_when_nothing_is_saved(env):
    from routes import users as users_routes

    c, db, uid = env
    c._transport.app.include_router(users_routes.router)
    got = (await c.get("/users/preferences")).json()
    assert (
        got["job_tag_days"],
        got["job_old_days"],
        got["followup_days"],
        got["saved_followup_days"],
    ) == (10, 30, 14, 7)


# ── crawl result and Greenhouse dates ───────────────────────────────────────
@pytest.mark.anyio
async def test_a_crawl_reports_how_many_new_jobs_were_already_old(
    mongo_db, monkeypatch
):
    from services import ats_boards_crawler as ats
    from tests.test_crawlers import _listing

    res = await mongo_db.users.insert_one(
        {
            "email": "n@example.com",
            "primary_role": "Backend Engineer",
            "key_skills": ["Python"],
            "ats_boards": ["greenhouse:acme"],
        }
    )
    old = (datetime.now(timezone.utc) - timedelta(days=80)).isoformat()
    rows = [
        _listing("Backend Engineer", "https://x.test/1", posted=old),
        _listing("Backend Engineer II", "https://x.test/2", posted=old),
        _listing("Backend Engineer III", "https://x.test/3"),
    ]

    async def fake(client, slug):
        return rows

    monkeypatch.setitem(ats._FETCHERS, "greenhouse", fake)
    out = await ats.crawl_jobs_for_user_ats_boards({"_id": res.inserted_id})
    assert out["stored"] == 3
    assert out["new_old"] == 2


@pytest.mark.anyio
async def test_greenhouse_uses_first_published_never_updated_at():
    from services import ats_boards_crawler as ats

    payload = {
        "jobs": [
            {
                "title": "A",
                "absolute_url": "u1",
                "content": "x" * 100,
                "first_published": "2026-01-05T00:00:00Z",
                "updated_at": "2026-12-20T00:00:00Z",
            },
            {
                "title": "B",
                "absolute_url": "u2",
                "content": "x" * 100,
                "updated_at": "2026-12-20T00:00:00Z",
            },
        ]
    }

    def handler(request):
        return httpx.Response(200, json=payload)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        jobs = await ats._fetch_greenhouse(client, "acme")
    assert jobs[0]["posted_at"] == "2026-01-05T00:00:00Z"
    assert (
        jobs[1]["posted_at"] is None
    )  # updated_at is an edit date, not a posting date


@pytest.mark.parametrize("raw,year", [(1764583200000, 2025), (1764583200, 2025)])
def test_epoch_dates_in_seconds_or_milliseconds_read_as_the_same_day(raw, year):
    from services import ats_boards_crawler as ats

    assert ats._posted_iso(raw).startswith(f"{year}-12-01")
