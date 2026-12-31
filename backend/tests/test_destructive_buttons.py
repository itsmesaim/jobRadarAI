"""The buttons that delete things or re-run the AI: Clean up jobs, Delete CV, Delete account,
the admin's Delete user and Force re-rate. Each removes what it says, only for the right user,
and nothing it should keep."""

from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId
from fastapi import BackgroundTasks, HTTPException

from config import settings
from routes import admin as admin_routes
from routes import cv as cv_routes
from routes import jobs as jobs_routes
from routes import users as users_routes
from services import rating as rating_mod

NOW = datetime.now(timezone.utc)
OLD = NOW - timedelta(days=90)


@pytest.fixture
async def world(mongo_db):
    me, other = ObjectId(), ObjectId()
    await mongo_db.users.insert_many(
        [
            {
                "_id": me,
                "email": "me@example.com",
                "name": "Me",
                "cv": {"raw_text": "my cv", "structured": {"name": "Me"}},
                "cv_embedding": [0.1],
                "about_me_from_cv": "summary of my cv",
            },
            {"_id": other, "email": "other@example.com", "name": "Other"},
        ]
    )
    return str(me), str(other), mongo_db


async def _job(db, owner, title, **extra):
    r = await db.jobs.insert_one(
        {"crawled_by": owner, "title": title, "crawled_at": OLD, **extra}
    )
    return r.inserted_id


async def _titles(db, owner):
    return {j["title"] async for j in db.jobs.find({"crawled_by": owner})}


# ── Clean up jobs ────────────────────────────────────────────────────────────


@pytest.mark.anyio
async def test_cleanup_old_removes_untouched_old_jobs_but_never_worked_on_ones(world):
    me, other, db = world
    await _job(db, me, "untouched old")
    await _job(db, me, "saved", **{f"status_{me}": "SAVED"})
    await _job(
        db, me, "has chat", job_threads={me: [{"role": "user", "content": "hi"}]}
    )
    await _job(db, me, "has pack", apply_pack_cache={me: {"content": {}}})
    await _job(db, me, "fresh", crawled_at=NOW)
    await _job(db, other, "someone else's old job")
    user = await db.users.find_one({"_id": ObjectId(me)})
    req = jobs_routes.UserCleanupRequest(filter_type="old", older_than_days=30)

    preview = await jobs_routes.preview_user_cleanup(req, user=user)
    assert preview["count"] == 1  # what the button promises is what it deletes
    out = await jobs_routes.execute_user_cleanup(req, user=user)
    assert out["deleted"] == 1
    assert await _titles(db, me) == {"saved", "has chat", "has pack", "fresh"}
    assert await _titles(db, other) == {"someone else's old job"}


@pytest.mark.anyio
async def test_cleanup_by_status_and_unrated_only_touch_my_jobs(world):
    me, other, db = world
    await _job(db, me, "rejected", **{f"status_{me}": "REJECTED"})
    await _job(db, me, "saved", **{f"status_{me}": "SAVED"})
    await _job(db, other, "their rejected", **{f"status_{other}": "REJECTED"})
    user = await db.users.find_one({"_id": ObjectId(me)})
    req = jobs_routes.UserCleanupRequest(filter_type="by_status", statuses=["REJECTED"])
    assert (await jobs_routes.execute_user_cleanup(req, user=user))["deleted"] == 1
    assert await _titles(db, me) == {"saved"}
    assert await _titles(db, other) == {"their rejected"}
    await _job(db, me, "untouched")
    out = await jobs_routes.execute_user_cleanup(
        jobs_routes.UserCleanupRequest(filter_type="unrated"), user=user
    )
    assert out["deleted"] == 1 and await _titles(db, me) == {"saved"}
    assert await _titles(db, other) == {"their rejected"}


# Unrated jobs the user did something with, as the app stores them.
def _worked_on(me):
    return {
        "applied": {f"status_{me}": "APPLIED", f"status_at_{me}": NOW},
        "saved": {f"status_{me}": "SAVED"},
        "interviewing": {f"status_{me}": "INTERVIEWING"},
        "offer": {f"status_{me}": "OFFER"},
        "moved and moved back": {f"status_{me}": "NEW", f"status_at_{me}": NOW},
        "has chat": {"job_threads": {me: [{"role": "user", "content": "hi"}]}},
        "has pack": {"apply_pack_cache": {me: {"content": {}}}},
    }


async def _seed_board(db, me):
    for title, extra in _worked_on(me).items():
        await _job(db, me, title, **extra)
    await _job(db, me, "untouched")
    await _job(db, me, "status new", job_threads={me: []}, **{f"status_{me}": "NEW"})
    await _job(
        db, me, "rejected", **{f"status_{me}": "REJECTED", f"status_at_{me}": NOW}
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    "req,gone",
    [
        ({"filter_type": "unrated"}, {"untouched", "status new"}),
        ({"filter_type": "old"}, {"untouched", "status new"}),
        (
            {"filter_type": "by_status", "statuses": ["APPLIED", "OFFER", "REJECTED"]},
            {"rejected"},
        ),
        ({"filter_type": "by_status", "statuses": ["APPLIED", "SAVED"]}, set()),
        ({"filter_type": "by_status"}, {"rejected"}),  # the server's own default
    ],
)
async def test_no_cleanup_deletes_a_job_the_user_worked_on(world, req, gone):
    me, _, db = world
    await _seed_board(db, me)
    before = await _titles(db, me)
    user = await db.users.find_one({"_id": ObjectId(me)})
    req = jobs_routes.UserCleanupRequest(**req)
    preview = await jobs_routes.preview_user_cleanup(req, user=user)
    out = await jobs_routes.execute_user_cleanup(req, user=user)
    assert preview["count"] == out["deleted"] == len(gone)
    assert before - await _titles(db, me) == gone


@pytest.mark.anyio
@pytest.mark.parametrize(
    "filter_type,extra",
    [
        ("all", {}),
        ("unrated", {}),
        ("old", {}),
        ("by_status", {"statuses": ["APPLIED", "REJECTED"]}),
    ],
)
async def test_admin_cleanup_keeps_worked_on_jobs_too(world, admin, filter_type, extra):
    me, _, db = world
    await _seed_board(db, me)
    req = admin_routes.JobCleanupRequest(
        user_id=me, filter_type=filter_type, dry_run=False, **extra
    )
    await admin_routes.cleanup_user_jobs(req, user=admin)
    assert set(_worked_on(me)) <= await _titles(db, me)


@pytest.mark.anyio
async def test_not_for_me_hides_a_hand_added_job_and_cleanup_keeps_it(world, admin):
    me, _, db = world
    user = await db.users.find_one({"_id": ObjectId(me)})
    jid = await _job(
        db, me, "pasted by hand", source="manual", full_text="Build APIs.\n" * 40
    )
    await _job(db, me, "crawled, hidden", source="greenhouse", **{f"hidden_{me}": True})
    await jobs_routes.hide_job(str(jid), BackgroundTasks(), reason=None, user=user)
    kept = {"pasted by hand", "crawled, hidden"}

    for filter_type in ("unrated", "old", "by_status"):
        req = jobs_routes.UserCleanupRequest(filter_type=filter_type)
        preview = await jobs_routes.preview_user_cleanup(req, user=user)
        out = await jobs_routes.execute_user_cleanup(req, user=user)
        assert preview["count"] == out["deleted"] == 0
    for filter_type in ("all", "unrated", "old"):
        req = admin_routes.JobCleanupRequest(
            user_id=me, filter_type=filter_type, dry_run=False
        )
        await admin_routes.cleanup_user_jobs(req, user=admin)
    assert await _titles(db, me) == kept

    await jobs_routes.unhide_job(str(jid), BackgroundTasks(), user=user)
    job = await db.jobs.find_one({"_id": jid})
    assert f"hidden_{me}" not in job and job["full_text"].startswith("Build APIs.")


# ── Delete CV ────────────────────────────────────────────────────────────────


@pytest.mark.anyio
async def test_delete_cv_removes_the_cv_its_summary_and_the_packs_built_from_it(world):
    me, other, db = world
    await _job(db, me, "with pack", apply_pack_cache={me: {"content": {"cv": "text"}}})
    await _job(db, me, "no pack")
    await _job(db, other, "their pack", apply_pack_cache={other: {"content": {}}})
    user = await db.users.find_one({"_id": ObjectId(me)})
    await cv_routes.delete_my_cv(user=user)
    after = await db.users.find_one({"_id": ObjectId(me)})
    for gone in ("cv", "cv_embedding", "about_me_from_cv"):
        assert gone not in after
    assert after["email"] == "me@example.com"  # the account stays
    mine = await db.jobs.find_one({"title": "with pack"})
    assert not (mine.get("apply_pack_cache") or {})
    assert await db.jobs.count_documents({"crawled_by": me}) == 2  # jobs stay
    assert "apply_pack_cache" in await db.jobs.find_one({"title": "their pack"})
    # a second click on a CV that is already gone is harmless
    await cv_routes.delete_my_cv(user=after)


# ── Delete account ───────────────────────────────────────────────────────────


async def _seed_everything(db, me, other):
    await _job(db, me, "mine")
    await _job(db, other, "theirs")
    await db.support_messages.insert_many(
        [
            {"user_id": me, "email": "me@example.com", "message": "private words"},
            {"user_id": other, "email": "other@example.com", "message": "theirs"},
        ]
    )
    await db.ai_events.insert_many(
        [
            {"user_id": me, "email": "me@example.com", "kind": "x"},
            {"user_id": other, "email": "other@example.com", "kind": "x"},
        ]
    )
    await db.ai_usage_log.insert_one({"user_id": me, "cost_usd": 0.01})


@pytest.mark.anyio
async def test_delete_account_removes_everything_stored_about_me_and_keeps_the_ledger(
    world, monkeypatch
):
    me, other, db = world
    await _seed_everything(db, me, other)
    monkeypatch.setattr(users_routes, "verify_password", lambda p, h: True)
    user = {**(await db.users.find_one({"_id": ObjectId(me)})), "password_hash": "x"}
    await users_routes.delete_account(
        users_routes.DeleteAccountRequest(password="pw"), user=user
    )
    assert await db.users.count_documents({"_id": ObjectId(me)}) == 0
    assert await _titles(db, me) == set()
    assert await db.support_messages.count_documents({"user_id": me}) == 0
    assert await db.ai_events.count_documents({"user_id": me}) == 0
    # the other person is untouched, and the cost ledger (no email, no text) is kept
    assert await db.users.count_documents({"_id": ObjectId(other)}) == 1
    assert await _titles(db, other) == {"theirs"}
    assert await db.support_messages.count_documents({"user_id": other}) == 1
    assert await db.ai_usage_log.count_documents({"user_id": me}) == 1


@pytest.mark.anyio
async def test_delete_account_with_a_wrong_password_deletes_nothing(world, monkeypatch):
    me, other, db = world
    await _seed_everything(db, me, other)
    monkeypatch.setattr(users_routes, "verify_password", lambda p, h: False)
    user = {**(await db.users.find_one({"_id": ObjectId(me)})), "password_hash": "x"}
    with pytest.raises(HTTPException) as err:
        await users_routes.delete_account(
            users_routes.DeleteAccountRequest(password="nope"), user=user
        )
    assert err.value.status_code == 400
    assert await db.users.count_documents({"_id": ObjectId(me)}) == 1
    assert await _titles(db, me) == {"mine"}


# ── Admin: delete user ───────────────────────────────────────────────────────


@pytest.fixture
def admin(monkeypatch):
    monkeypatch.setattr(settings, "admin_email", "boss@example.com")
    return {"_id": ObjectId(), "email": "boss@example.com"}


@pytest.mark.anyio
async def test_admin_delete_user_erases_the_user_and_leaves_an_audit_line(world, admin):
    me, other, db = world
    await _seed_everything(db, me, other)
    out = await admin_routes.delete_user(me, user=admin)
    assert out["deleted_user"] == "me@example.com" and out["deleted_jobs"] == 1
    assert await db.users.count_documents({"_id": ObjectId(me)}) == 0
    assert await db.support_messages.count_documents({"user_id": me}) == 0
    assert await _titles(db, other) == {"theirs"}
    log = await db.admin_log.find_one({"action": "delete_user"})
    assert log and log["admin"] == "boss@example.com" and me in log["detail"]
    assert "me@example.com" not in log["detail"]  # D5: the id only


@pytest.mark.anyio
async def test_admin_delete_user_refuses_the_admin_account_and_non_admins(world, admin):
    me, other, db = world
    boss_id = ObjectId()
    await db.users.insert_one({"_id": boss_id, "email": "boss@example.com"})
    with pytest.raises(HTTPException) as err:
        await admin_routes.delete_user(str(boss_id), user=admin)
    assert err.value.status_code == 400
    assert await db.users.count_documents({"_id": boss_id}) == 1
    with pytest.raises(HTTPException) as err:
        await admin_routes.delete_user(
            other, user={"_id": ObjectId(me), "email": "me@example.com"}
        )
    assert err.value.status_code == 403
    assert await db.users.count_documents({"_id": ObjectId(other)}) == 1


# ── Admin: force re-rate ─────────────────────────────────────────────────────


@pytest.mark.anyio
async def test_force_rerate_takes_old_untouched_jobs_but_the_normal_queue_does_not(
    world,
):
    me, _, db = world
    await _job(db, me, "old untouched", ratings={me: {"score": 5, "verdict": "ok"}})
    await _job(
        db, me, "fresh", crawled_at=NOW, ratings={me: {"score": 5, "verdict": "ok"}}
    )
    user = await db.users.find_one({"_id": ObjectId(me)})
    every = jobs_routes._rerate_queue_filter(me, "all")
    normal = {j["title"] for j in await rating_mod.rateable_jobs(db, user, every)}
    forced = {
        j["title"]
        for j in await rating_mod.rateable_jobs(db, user, every, include_old=True)
    }
    assert normal == {"fresh"} and forced == {"old untouched", "fresh"}


@pytest.mark.anyio
async def test_the_rate_all_route_passes_include_old_only_for_scope_all(
    world, admin, monkeypatch
):
    me, _, db = world
    await _job(db, me, "old untouched", ratings={me: {"score": 5, "verdict": "ok"}})
    seen = []

    async def fake_run(user, queue_filter=None, top_n=None, include_old=False):
        seen.append(include_old)

    async def ok(*a, **k):
        return True, ""

    async def plenty(*a, **k):
        return 50

    monkeypatch.setattr(jobs_routes, "rate_all_jobs_for_user", fake_run)
    monkeypatch.setattr(jobs_routes, "check_ai_token_quota", ok)
    monkeypatch.setattr(jobs_routes, "get_remaining_ratings", plenty)
    admin_user = {
        **(await db.users.find_one({"_id": ObjectId(me)})),
        "email": admin["email"],
    }
    await db.users.update_one(
        {"_id": ObjectId(me)}, {"$set": {"email": admin["email"]}}
    )

    bg = BackgroundTasks()
    out = await jobs_routes.rate_all(bg, scope="all", user=admin_user)
    assert out["queued"] == 1  # the count the button shows includes the old job
    await bg()
    bg = BackgroundTasks()
    await jobs_routes.rate_all(bg, scope="saved", user=admin_user)
    await bg()
    assert seen == [True]  # "saved" had nothing queued, "all" ran with include_old


@pytest.mark.anyio
async def test_force_rerate_is_admin_only(world, monkeypatch):
    me, _, db = world
    monkeypatch.setattr(settings, "admin_email", "boss@example.com")
    user = await db.users.find_one({"_id": ObjectId(me)})
    with pytest.raises(HTTPException) as err:
        await jobs_routes.rate_all(BackgroundTasks(), scope="all", user=user)
    assert err.value.status_code == 403


# ── Admin actions leave a trail and refuse bad ids ───────────────────────────


@pytest.mark.anyio
async def test_admin_suspend_cleanup_and_delete_each_write_an_audit_line(world, admin):
    me, other, db = world
    await _job(db, me, "to clean")
    await admin_routes.suspend_user(
        me, admin_routes.UserSuspendUpdate(suspended=True, reason="spam"), user=admin
    )
    await admin_routes.suspend_user(
        me, admin_routes.UserSuspendUpdate(suspended=False), user=admin
    )
    out = await admin_routes.cleanup_user_jobs(
        admin_routes.JobCleanupRequest(user_id=me, filter_type="all", dry_run=False),
        user=admin,
    )
    assert out["deleted"] == 1
    dry = await admin_routes.cleanup_user_jobs(
        admin_routes.JobCleanupRequest(user_id=me, filter_type="all", dry_run=True),
        user=admin,
    )
    assert dry["dry_run"] is True
    await admin_routes.delete_user(other, user=admin)
    actions = [a["action"] async for a in db.admin_log.find({}).sort("at", 1)]
    # a dry run changes nothing, so it leaves no line
    assert actions == ["user_suspend", "user_reactivate", "jobs_cleanup", "delete_user"]


@pytest.mark.anyio
async def test_admin_user_actions_answer_404_or_400_not_a_server_error(world, admin):
    me, _, db = world
    for call in (
        admin_routes.delete_user("not-an-id", user=admin),
        admin_routes.suspend_user(
            "not-an-id", admin_routes.UserSuspendUpdate(suspended=True), user=admin
        ),
    ):
        with pytest.raises(HTTPException) as err:
            await call
        assert err.value.status_code == 404
    self_id = str(ObjectId())
    await db.users.insert_one({"_id": ObjectId(self_id), "email": "boss@example.com"})
    me_admin = {"_id": ObjectId(self_id), "email": "boss@example.com"}
    with pytest.raises(HTTPException) as err:
        await admin_routes.suspend_user(
            self_id, admin_routes.UserSuspendUpdate(suspended=True), user=me_admin
        )
    assert err.value.status_code == 400
    assert not (await db.users.find_one({"_id": ObjectId(self_id)})).get("suspended")
