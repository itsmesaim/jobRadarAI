"""Credits mode: one AI allowance pays for ratings, chat, CV reads and tailored CVs."""

import pytest
from bson import ObjectId

from config import settings
from services import limits


@pytest.fixture
async def user(mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "credits_only", True)
    monkeypatch.setattr(settings, "admin_email", "admin@example.com")
    monkeypatch.setattr(settings, "free_daily_token_limit", 100_000)
    monkeypatch.setattr(settings, "free_monthly_token_limit", 0)
    monkeypatch.setattr(settings, "apply_pack_min_tokens", 60_000)

    async def no_estimate(
        user,
    ):  # these tests cover the fixed floor; estimates have their own tests
        return None

    monkeypatch.setattr(limits, "_pack_estimate_credits", no_estimate)
    doc = {"_id": ObjectId(), "email": "c@example.com", "name": "C"}
    await mongo_db.users.insert_one(doc)
    return doc


async def _spend(db, user, tokens):
    from datetime import datetime, timedelta, timezone

    await db.users.update_one(
        {"_id": user["_id"]},
        {
            "$set": {
                "usage.ai_daily.total_tokens": tokens,
                "usage.last_reset": datetime.now(timezone.utc) + timedelta(hours=12),
            }
        },
    )
    return await db.users.find_one({"_id": user["_id"]})


@pytest.mark.anyio
async def test_counters_do_not_gate_anything(mongo_db, user, monkeypatch):
    monkeypatch.setattr(settings, "free_rating_limit", 1)
    monkeypatch.setattr(settings, "free_chat_message_limit", 1)
    monkeypatch.setattr(settings, "free_cv_upload_limit", 1)
    for _ in range(3):
        assert (await limits.check_and_increment_rating(user))[0]
        assert (await limits.check_and_increment_chat(user))[0]
        assert (await limits.check_and_increment_cv_upload(user))[0]
    doc = await mongo_db.users.find_one({"_id": user["_id"]})
    assert not (doc.get("usage") or {}).get("ratings")
    assert not (doc.get("usage") or {}).get("chat_messages")


@pytest.mark.anyio
async def test_empty_allowance_blocks_every_feature(mongo_db, user):
    user = await _spend(mongo_db, user, 100_000)
    assert not (await limits.check_and_increment_rating(user))[0]
    assert not (await limits.check_and_increment_chat(user))[0]
    ok, msg, _ = await limits.check_and_increment_apply_pack(user)
    assert not ok and "credits" in msg


@pytest.mark.anyio
async def test_pack_needs_room_to_finish(mongo_db, user):
    user = await _spend(mongo_db, user, 50_000)  # 50k left < 60k minimum
    ok, msg, _ = await limits.check_and_increment_apply_pack(user)
    assert not ok and "60 credits" in msg and "50 left" in msg
    # chat and rating still fine: they cost a few credits each
    assert (await limits.check_and_increment_chat(user))[0]
    user = await _spend(mongo_db, user, 30_000)
    assert (await limits.check_and_increment_apply_pack(user))[0]


@pytest.mark.anyio
async def test_usage_reports_credits(mongo_db, user):
    await _spend(mongo_db, user, 12_500)
    u = await limits.get_user_usage(str(user["_id"]))
    assert u["credits_only"] is True
    assert u["daily_credits_used"] == 12
    assert u["daily_credits_limit"] == 100
    assert u["daily_credits_remaining"] == 87
    assert u["rating_limit"] == 9999 and u["apply_pack_limit"] == 9999


@pytest.mark.anyio
async def test_topup_spent_only_after_free_allowance(mongo_db, user):
    from services.ai_usage import record_ai_usage

    from tests.conftest import flat_price

    await flat_price("p", "m")  # 1000 tokens = 1 credit
    await _spend(mongo_db, user, 0)
    await limits.add_topup(str(user["_id"]), 50_000, months=None)
    # 60k call: 100k daily free covers it, top-up untouched
    await record_ai_usage(
        str(user["_id"]), operation="t", provider="p", model="m", prompt_tokens=60_000
    )
    doc = await mongo_db.users.find_one({"_id": user["_id"]})
    assert (doc["credits_topup"].get("used") or 0) == 0
    # next 60k: 40k free left, 20k charged to the top-up
    await record_ai_usage(
        str(user["_id"]), operation="t", provider="p", model="m", prompt_tokens=60_000
    )
    doc = await mongo_db.users.find_one({"_id": user["_id"]})
    assert doc["credits_topup"]["used"] == 20_000
    assert limits.topup_remaining(doc) == 30_000


@pytest.mark.anyio
async def test_topup_unblocks_exhausted_user_and_expires(mongo_db, user):
    from datetime import datetime, timedelta, timezone

    user = await _spend(mongo_db, user, 100_000)
    assert not (await limits.check_and_increment_chat(user))[0]
    await limits.add_topup(str(user["_id"]), 80_000, months=1)
    user = await mongo_db.users.find_one({"_id": user["_id"]})
    assert (await limits.check_and_increment_chat(user))[0]
    assert (await limits.check_and_increment_apply_pack(user))[0]  # 80k >= 60k floor
    await mongo_db.users.update_one(
        {"_id": user["_id"]},
        {
            "$set": {
                "credits_topup.expires_at": (
                    datetime.now(timezone.utc) - timedelta(days=1)
                ).isoformat()
            }
        },
    )
    user = await mongo_db.users.find_one({"_id": user["_id"]})
    assert not (await limits.check_and_increment_chat(user))[0]


@pytest.mark.anyio
async def test_dated_recharge_never_puts_an_expiry_on_a_lifetime_balance(
    mongo_db, user
):
    uid = str(user["_id"])
    await limits.add_topup(uid, 5_000_000, months=None)  # lifetime
    await limits.add_topup(uid, 100_000, months=1)  # "for 1 month"
    top = (await mongo_db.users.find_one({"_id": user["_id"]}))["credits_topup"]
    assert top["tokens"] == 5_100_000
    assert top["expires_at"] is None


@pytest.mark.anyio
async def test_lifetime_recharge_removes_the_expiry_of_a_dated_balance(mongo_db, user):
    uid = str(user["_id"])
    await limits.add_topup(uid, 100_000, months=1)
    await limits.add_topup(uid, 100_000, months=None)
    top = (await mongo_db.users.find_one({"_id": user["_id"]}))["credits_topup"]
    assert top["expires_at"] is None


@pytest.mark.anyio
async def test_dated_recharge_on_a_dated_balance_extends_it(mongo_db, user):
    from datetime import datetime

    uid = str(user["_id"])
    await limits.add_topup(uid, 100_000, months=1)
    first = (await mongo_db.users.find_one({"_id": user["_id"]}))["credits_topup"][
        "expires_at"
    ]
    await limits.add_topup(uid, 100_000, months=1)
    second = (await mongo_db.users.find_one({"_id": user["_id"]}))["credits_topup"][
        "expires_at"
    ]
    assert datetime.fromisoformat(second) > datetime.fromisoformat(first)


@pytest.mark.anyio
async def test_dated_recharge_on_an_empty_balance_starts_a_new_expiry(mongo_db, user):
    await limits.add_topup(str(user["_id"]), 100_000, months=2)
    top = (await mongo_db.users.find_one({"_id": user["_id"]}))["credits_topup"]
    assert top["expires_at"] is not None
