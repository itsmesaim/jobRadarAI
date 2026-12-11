"""Customer payments, utilisation and what is left after the AI bill."""

from datetime import datetime, timezone

import pytest
from bson import ObjectId

from services import ai_billing, earnings

pytestmark = pytest.mark.anyio


async def _user(db, email):
    r = await db.users.insert_one(
        {"email": email, "name": "Riley", "credits_topup": {"tokens": 0}}
    )
    return str(r.inserted_id)


async def test_payers_utilisation_and_what_is_left(mongo_db):
    uid = await _user(mongo_db, "riley@example.com")
    await earnings.record_payment(uid, 10, 400, "bank transfer", "admin@example.com")
    await earnings.record_payment(uid, 5, 200, "", "admin@example.com")
    await mongo_db.users.update_one(
        {"_id": ObjectId(uid)},
        {"$set": {"credits_topup.used": 150_000}},  # 150 credits
    )
    now = datetime.now(timezone.utc)
    await mongo_db.ai_usage_log.insert_many(
        [
            {"user_id": uid, "at": now, "cost_usd": 1.25},
            {
                "user_id": uid,
                "at": now,
                "cost_usd": 0.75,
                "refunded_at": now,
            },  # not counted
            {"user_id": "someone-on-the-free-tier", "at": now, "cost_usd": 0.5},
        ]
    )
    r = await earnings.report()
    assert (
        r["revenue_usd"] == 15.0 and r["ai_cost_usd"] == 1.75 and r["left_usd"] == 13.25
    )
    p = r["payers"][0]
    assert (
        p["credits_bought"],
        p["credits_used"],
        p["credits_left"],
        p["used_pct"],
    ) == (600, 150, 450, 25)
    assert p["ai_cost_usd"] == 1.25 and p["left_usd"] == 13.75 and p["payments"] == 2
    assert r["month"]["revenue_usd"] == 15.0


async def test_bad_amounts_are_refused_and_gifts_leave_no_row(mongo_db):
    uid = await _user(mongo_db, "gift@example.com")
    for bad in (0, -5, 2_000_000):
        with pytest.raises(ValueError):
            await earnings.record_payment(uid, bad, 10, "", "a@example.com")
    assert (await earnings.report())["payers"] == []


async def test_old_providers_move_to_two_dollars_once(mongo_db):
    await mongo_db.ai_balance.insert_one({"_id": "openai", "low_usd": 5.0})
    await ai_billing.migrate_low_line_to_two()
    assert (await mongo_db.ai_balance.find_one({"_id": "openai"}))["low_usd"] == 2.0
    await ai_billing.set_threshold("openai", 7)  # admin edit after the migration
    await ai_billing.migrate_low_line_to_two()
    assert (await mongo_db.ai_balance.find_one({"_id": "openai"}))["low_usd"] == 7.0
