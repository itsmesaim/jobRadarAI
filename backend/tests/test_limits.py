"""Daily quotas behind the 'N left' counts on Search / Rate / CV build buttons."""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId

from config import settings
from services import limits


@pytest.fixture
async def make_user(mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "admin_email", "admin@example.com")
    monkeypatch.setattr(settings, "free_search_limit", 3)
    monkeypatch.setattr(settings, "free_rating_limit", 10)
    monkeypatch.setattr(settings, "free_apply_pack_limit", 1)
    monkeypatch.setattr(settings, "free_cv_upload_limit", 3)
    monkeypatch.setattr(settings, "free_daily_token_limit", 1000)
    monkeypatch.setattr(settings, "free_monthly_token_limit", 0)

    async def make(**fields):
        doc = {"_id": ObjectId(), "email": "tester@example.com", **fields}
        await mongo_db.users.insert_one(doc)
        return doc

    return make


@pytest.mark.anyio
async def test_search_counts_down_then_blocks(make_user):
    u = await make_user()
    remaining = [(await limits.check_and_increment_search(u))[2] for _ in range(3)]
    assert remaining == [2, 1, 0]
    allowed, msg, _ = await limits.check_and_increment_search(u)
    assert not allowed and "3/day" in msg


@pytest.mark.anyio
async def test_button_counts_match_usage_endpoint(make_user):
    u = await make_user()
    await limits.check_and_increment_search(u)
    await limits.check_and_increment_apply_pack(u)
    usage = await limits.get_user_usage(str(u["_id"]))
    assert (usage["searches_used"], usage["search_limit"]) == (1, 3)
    assert (usage["apply_packs_used"], usage["apply_pack_limit"]) == (1, 1)
    assert await limits.get_remaining_apply_packs(u) == 0
    assert await limits.get_remaining_ratings(u) == 10


@pytest.mark.anyio
async def test_rating_batch_cannot_exceed_limit(make_user):
    u = await make_user()
    ok, _, left = await limits.check_and_increment_rating(u, jobs_to_rate=8)
    assert ok and left == 2
    ok, msg, left = await limits.check_and_increment_rating(u, jobs_to_rate=3)
    assert not ok and left == 2 and "10/day" in msg


@pytest.mark.anyio
async def test_rating_counter_resyncs_with_real_rated_jobs(make_user, mongo_db):
    u = await make_user()
    uid = str(u["_id"])
    now = datetime.now(timezone.utc)
    await mongo_db.jobs.insert_many(
        [
            {"crawled_by": uid, "ratings": {uid: {"score": 7, "rated_at": now}}}
            for _ in range(4)
        ]
    )
    assert await limits.get_remaining_ratings(u) == 6  # counter said 0, DB truth is 4


@pytest.mark.anyio
async def test_refunds_never_go_negative(make_user, mongo_db):
    u = await make_user()
    await limits.check_and_increment_apply_pack(u)
    await limits.refund_apply_pack(str(u["_id"]))
    await limits.refund_apply_pack(str(u["_id"]))
    await limits.refund_rating(str(u["_id"]), count=5)
    doc = await mongo_db.users.find_one({"_id": u["_id"]})
    assert doc["usage"]["apply_packs"] == 0
    assert doc["usage"].get("ratings", 0) == 0


@pytest.mark.anyio
async def test_apply_pack_disabled_when_limit_zero(make_user):
    u = await make_user(admin_overrides={"apply_pack_limit": 0})
    ok, msg, _ = await limits.check_and_increment_apply_pack(u)
    assert not ok and "premium" in msg


@pytest.mark.anyio
async def test_token_cap_blocks_every_ai_button(make_user):
    u = await make_user(
        usage={
            "last_reset": datetime.now(timezone.utc) + timedelta(hours=1),
            "ai_daily": {"total_tokens": 1000},
        }
    )
    for check in (
        limits.check_and_increment_search,
        limits.check_and_increment_apply_pack,
    ):
        ok, msg, _ = await check(u)
        assert not ok and "AI credits" in msg


@pytest.mark.anyio
async def test_new_day_resets_counters(make_user):
    yesterday = datetime.now(timezone.utc) - timedelta(days=2)
    u = await make_user(
        usage={"searches": 3, "apply_packs": 1, "last_reset": yesterday}
    )
    ok, _, left = await limits.check_and_increment_search(u)
    assert ok and left == 2


@pytest.mark.anyio
async def test_day_boundary_uses_user_timezone(make_user):
    """Reset happens at the user's local midnight, not UTC midnight."""
    from services.user_time import user_day_start_utc

    now = datetime(2026, 12, 7, 3, 0, tzinfo=timezone.utc)  # 19:00 Dec 6 in LA
    la = user_day_start_utc({"timezone": "America/Los_Angeles"}, now)
    assert la == datetime(2026, 12, 6, 8, 0, tzinfo=timezone.utc)
    bad = user_day_start_utc({"timezone": "Not/AZone"}, now)
    assert bad == datetime(2026, 12, 7, 0, 0, tzinfo=timezone.utc)


@pytest.mark.anyio
async def test_unlimited_access_paths(make_user):
    admin = await make_user(email="ADMIN@example.com")
    assert (await limits.check_and_increment_search(admin))[2] == -1
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    assert limits._has_unlimited_access(
        {"admin_overrides": {"full_access_until": future}}
    )
    assert not limits._has_unlimited_access(
        {"admin_overrides": {"full_access_until": past}}
    )
    assert not limits._has_unlimited_access(
        {"admin_overrides": {"full_access_until": "junk"}}
    )


@pytest.mark.anyio
async def test_parallel_clicks_cannot_exceed_limit(make_user):
    """Double-click / two tabs: only `limit` requests may get through."""
    u = await make_user()
    searches = await asyncio.gather(
        *[limits.check_and_increment_search(u) for _ in range(6)]
    )
    assert sum(1 for ok, _, _ in searches if ok) == 3
    packs = await asyncio.gather(
        *[limits.check_and_increment_apply_pack(u) for _ in range(4)]
    )
    assert sum(1 for ok, _, _ in packs if ok) == 1
    uploads = await asyncio.gather(
        *[limits.check_and_increment_cv_upload(u) for _ in range(5)]
    )
    assert sum(1 for ok, _ in uploads if ok) == 3


@pytest.mark.anyio
@pytest.mark.parametrize(
    "check,limit",
    [
        ("check_and_increment_search", 3),
        ("check_and_increment_apply_pack", 1),
        ("check_and_increment_cv_upload", 3),
        ("check_and_increment_rating", 10),
    ],
)
async def test_late_day_reset_cannot_wipe_used_slots(make_user, mongo_db, check, limit):
    """Root cause of the parallel-click flake: a request that read the user
    BEFORE today's reset (last_reset missing/yesterday) reset the counters
    AFTER other requests had already taken slots, zeroing them."""
    u = await make_user()
    stale = await limits._get_fresh_user(str(u["_id"]))  # no usage.last_reset yet
    fn = getattr(limits, check)
    for _ in range(limit):
        assert (await fn(u))[0]
    await limits._reset_if_new_day(stale)  # the late, stale reset
    assert (await fn(u))[0] is False


@pytest.mark.anyio
async def test_rating_counter_sync_never_lowers_it(make_user, mongo_db):
    u = await make_user(usage={"ratings": 5})
    await limits._sync_ratings_counter(str(u["_id"]), 2)
    assert (await mongo_db.users.find_one({"_id": u["_id"]}))["usage"]["ratings"] == 5


@pytest.mark.anyio
async def test_chat_limit_counts_and_refunds(make_user, monkeypatch):
    monkeypatch.setattr(settings, "free_chat_message_limit", 2)
    user = await make_user()
    uid = str(user["_id"])
    assert (await limits.check_and_increment_chat(user))[0]
    await limits.refund_chat(uid)  # the AI call failed: slot comes back
    assert (await limits.check_and_increment_chat(user))[0]
    assert (await limits.check_and_increment_chat(user))[0]
    ok, msg = await limits.check_and_increment_chat(user)
    assert not ok and "chat limit" in msg
    await limits.refund_chat(uid)
    await limits.refund_chat(uid)
    await limits.refund_chat(uid)  # never goes below zero
    fresh = await limits._get_fresh_user(uid)
    assert fresh["usage"]["chat_messages"] == 0


@pytest.mark.anyio
async def test_in_progress_and_failed_ratings_do_not_count(make_user, mongo_db):
    from services.rating import _NON_BILLABLE_VERDICT_PREFIXES, RATING_IN_PROGRESS

    # the copies in limits must match the source of truth in rating
    assert limits.RATING_IN_PROGRESS == RATING_IN_PROGRESS
    for prefix in _NON_BILLABLE_VERDICT_PREFIXES:
        assert limits._NON_BILLABLE_VERDICT.match(prefix)

    user = await make_user()
    uid = str(user["_id"])
    now = datetime.now(timezone.utc)
    verdicts = [RATING_IN_PROGRESS, "Rating failed: timeout", "Good fit", "Weak fit"]
    await mongo_db.jobs.insert_many(
        [
            {"crawled_by": uid, "ratings": {uid: {"verdict": v, "rated_at": now}}}
            for v in verdicts
        ]
    )
    assert await limits.count_ratings_today(user) == 2


@pytest.mark.anyio
async def test_rating_count_ignores_in_flight_placeholders_and_refunded_failures(
    make_user, mongo_db
):
    """5 ratings must count as 5, not 10 (placeholders carry rated_at too)."""
    u = await make_user()
    uid = str(u["_id"])
    now = datetime.now(timezone.utc)
    real = [
        {
            "crawled_by": uid,
            "ratings": {uid: {"score": 7, "verdict": "Good match", "rated_at": now}},
        }
        for _ in range(5)
    ]
    placeholders = [
        {
            "crawled_by": uid,
            "ratings": {uid: {"verdict": limits.RATING_IN_PROGRESS, "rated_at": now}},
        }
        for _ in range(5)
    ]
    failed = [
        {
            "crawled_by": uid,
            "ratings": {uid: {"score": 0, "verdict": v, "rated_at": now}},
        }
        for v in (
            "Rating failed. Try again later.",
            "No CV uploaded",
            "JD text too short",
            "Hard filter: wrong country",
        )
    ]
    await mongo_db.jobs.insert_many(real + placeholders + failed)
    assert await limits.count_ratings_today(u) == 5
    assert await limits.get_remaining_ratings(u) == 5  # limit 10 - 5, not 0
