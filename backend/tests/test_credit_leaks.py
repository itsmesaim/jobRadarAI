"""#34 and #33: bought credits are only spent when the user pays for a call, and expired
ones stay expired. Read back the way the user's own screens read them."""

from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId

from config import settings
from services import ai_usage, limits

ONE = settings.credit_tokens


def _iso(days: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()


@pytest.fixture
async def account(mongo_db, monkeypatch):
    """A user with a 5 credit daily allowance and 100 bought credits."""
    monkeypatch.setattr(settings, "admin_email", "boss@example.com")
    uid = ObjectId()
    await mongo_db.users.insert_one(
        {
            "_id": uid,
            "email": " Riley@Example.com ",
            "admin_overrides": {
                "daily_token_limit": 5 * ONE,
                "monthly_token_limit": 50 * ONE,
            },
            "credits_topup": {"tokens": 100 * ONE, "used": 0, "expires_at": None},
            # today's counters are already started, so they are not reset on first read
            "usage": {"last_reset": datetime.now(timezone.utc)},
        }
    )

    async def use(calls=10):
        ledger = ai_usage.start_ledger()
        for _ in range(calls):
            await ai_usage.record_ai_usage(
                str(uid),
                operation="chat",
                provider="openai",
                model="unpriced-model",
                prompt_tokens=20_000,
                completion_tokens=2_000,
            )
        return ledger

    async def doc():
        return await mongo_db.users.find_one({"_id": uid})

    async def put(**fields):
        await mongo_db.users.update_one({"_id": uid}, {"$set": fields})

    return uid, use, doc, put


async def _shown(doc):
    q = await limits.get_ai_token_quota(await doc())
    return (
        q["daily_tokens_used"],
        q["monthly_tokens_used"],
        limits.topup_remaining(await doc()) // ONE,
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    "access",
    [
        {"full_access": True},
        {"full_access_until": _iso(3)},
        {"admin": True},
    ],
    ids=["full access", "temporary", "admin"],
)
async def test_free_access_spends_no_credits_and_no_allowance(account, access):
    uid, use, doc, put = account
    if access.pop("admin", False):
        await put(email="Boss@example.com ")
    else:
        await put(**{f"admin_overrides.{k}": v for k, v in access.items()})
    ledger = await use()
    assert sum(e["credits"] for e in ledger) == 0  # "this pack used N credits"
    await put(email="riley@example.com")
    await put(**{f"admin_overrides.{k}": None for k in access})  # access ends
    assert await _shown(doc) == (0, 0, 100)
    assert (await limits.check_ai_token_quota(await doc())) == (True, "")
    usage = (await doc())["usage"]["ai"]
    assert usage["llm_calls"] == 10 and usage["estimated_cost_usd"] > 0  # still logged


@pytest.mark.anyio
async def test_a_refunded_free_call_gives_nothing_back(account):
    uid, use, doc, put = account
    await use(2)  # paid from the allowance
    before = await _shown(doc)
    await put(**{"admin_overrides.full_access": True})
    await ai_usage.refund_ai_usage(str(uid), await use(3))
    await put(**{"admin_overrides.full_access": False})
    assert await _shown(doc) == before and before[0] > 0


@pytest.mark.anyio
async def test_without_free_access_calls_are_still_charged(account):
    _, use, doc, _ = account
    await use()
    daily, monthly, left = await _shown(doc)
    assert daily > 5 * ONE and monthly == daily and left < 100


@pytest.mark.anyio
@pytest.mark.parametrize("months", [1, None], ids=["for a month", "lifetime"])
@pytest.mark.parametrize("expired_at", [_iso(-40), "2026-01-31T10:00:00Z", "junk"])
async def test_a_recharge_does_not_revive_expired_credits(account, months, expired_at):
    uid, _, doc, put = account
    await put(
        credits_topup={"tokens": 1000 * ONE, "used": 3 * ONE, "expires_at": expired_at}
    )
    assert limits.topup_remaining(await doc()) == 0
    usage = await limits.add_topup(str(uid), 10 * ONE, months)
    assert usage["topup_credits_remaining"] == 10
    assert limits.topup_remaining(await doc()) == 10 * ONE


@pytest.mark.anyio
async def test_a_recharge_still_adds_to_credits_that_are_left(account):
    uid, _, doc, put = account
    await put(credits_topup={"tokens": 100 * ONE, "used": 40 * ONE, "expires_at": None})
    await limits.add_topup(str(uid), 10 * ONE, 1)
    assert limits.topup_remaining(await doc()) == 70 * ONE
