"""Provider balances: admin records what was paid, usage cuts it down."""

from datetime import datetime, timedelta, timezone

import pytest

from config import settings
from services import ai_billing as bill


async def _spend(provider="openai", model="gpt-5.4-nano", p=1_000_000, c=1_000_000):
    await bill.record_spend(
        provider, model, prompt_tokens=p, completion_tokens=c, calls=1
    )


@pytest.mark.anyio
async def test_topup_then_usage_reduces_remaining(mongo_db):
    await bill.set_price("openai", "gpt-5.4-nano", input_per_m=0.20, output_per_m=1.25)
    await bill.add_topup("openai", 10.0, "first")
    await _spend()  # 1M in + 1M out = 0.20 + 1.25
    o = {p["provider"]: p for p in (await bill.overview())["providers"]}["openai"]
    assert o["paid_usd"] == 10.0
    assert o["spent_usd"] == pytest.approx(1.45)
    assert o["remaining_usd"] == pytest.approx(8.55)


@pytest.mark.anyio
async def test_second_topup_adds(mongo_db):
    await bill.add_topup("openai", 5, "")
    await bill.add_topup("openai", 7.5, "")
    o = (await bill.overview())["providers"][0]
    assert o["paid_usd"] == 12.5 and len(o["topups"]) == 2


@pytest.mark.anyio
async def test_usage_before_any_topup_is_untracked_not_a_balance(mongo_db):
    await bill.set_price("openai", "m", input_per_m=1, output_per_m=1)
    await _spend(model="m", p=1000, c=1000)
    assert await mongo_db.ai_balance.count_documents({}) == 0
    o = (await bill.overview())["providers"][0]
    assert o["status"] == "untracked" and o["remaining_usd"] is None


@pytest.mark.anyio
async def test_unpriced_model_is_reported_not_silently_free(mongo_db, monkeypatch):
    for f in ("prompt", "completion", "embedding"):
        monkeypatch.setattr(settings, f"ai_cost_per_1k_{f}_tokens", 0)
    await bill.add_topup("mistral", 5, "")
    await _spend("mistral", "magistral", 1000, 1000)
    o = (await bill.overview())["providers"][0]
    assert o["spent_usd"] == 0
    assert o["unpriced_models"] == ["magistral"]


@pytest.mark.anyio
async def test_status_low_empty_and_runway(mongo_db):
    await bill.set_price("openai", "m", input_per_m=1, output_per_m=1)
    await bill.add_topup("openai", 10, "")
    await bill.set_threshold("openai", 4)
    await _spend(model="m", p=3_000_000, c=3_000_000)  # spent 6, left 4
    o = (await bill.overview())["providers"][0]
    assert o["status"] == "low"  # at or under the threshold
    assert o["runway_days"] == pytest.approx(4 / (6 / 7), rel=0.01)
    await _spend(model="m", p=5_000_000, c=0)
    assert (await bill.overview())["providers"][0]["status"] == "empty"


@pytest.mark.anyio
async def test_low_balance_alert_once_per_provider_per_day(mongo_db, monkeypatch):
    sent = []
    monkeypatch.setattr(bill, "send_billing_alert_email", lambda **k: sent.append(k))
    monkeypatch.setattr(settings, "admin_email", "admin@example.com")
    await bill.set_price("openai", "m", input_per_m=1, output_per_m=1)
    await bill.add_topup("openai", 10, "")
    await bill.set_threshold("openai", 9)
    await _spend(model="m", p=2_000_000, c=0)
    await bill.check_low_balances()
    await bill.check_low_balances()
    assert len(sent) == 1 and sent[0]["provider"] == "openai"
    monkeypatch.setattr(bill, "_today", lambda: "2099-01-01")
    await bill.check_low_balances()
    assert len(sent) == 2


@pytest.mark.anyio
async def test_healthy_balance_sends_nothing(mongo_db, monkeypatch):
    sent = []
    monkeypatch.setattr(bill, "send_billing_alert_email", lambda **k: sent.append(k))
    monkeypatch.setattr(settings, "admin_email", "admin@example.com")
    await bill.add_topup("openai", 100, "")
    await bill.check_low_balances()
    assert sent == []


@pytest.mark.anyio
async def test_flat_rate_fallback_and_bad_amounts(mongo_db, monkeypatch):
    with pytest.raises(ValueError):
        await bill.add_topup("openai", 0, "")
    with pytest.raises(ValueError):
        await bill.add_topup("openai", -5, "")
    monkeypatch.setattr(settings, "ai_cost_per_1k_prompt_tokens", 0.001)
    monkeypatch.setattr(settings, "ai_cost_per_1k_completion_tokens", 0.002)
    await bill.add_topup("openai", 10, "")
    await _spend("openai", "any", 1000, 1000)  # no explicit price: flat rates
    assert (await bill.overview())["providers"][0]["spent_usd"] == pytest.approx(0.003)


@pytest.mark.anyio
async def test_record_ai_usage_feeds_the_balance(mongo_db):
    from bson import ObjectId

    from services.ai_usage import record_ai_usage

    await bill.set_price("openai", "gpt-5.4-nano", input_per_m=0.20, output_per_m=1.25)
    await bill.add_topup("openai", 10, "")
    uid = ObjectId()
    await mongo_db.users.insert_one({"_id": uid, "email": "x@example.com"})
    await record_ai_usage(
        str(uid),
        operation="rating",
        provider="openai",
        model="gpt-5.4-nano",
        prompt_tokens=1_000_000,
        completion_tokens=0,
    )
    assert (await bill.overview())["providers"][0]["spent_usd"] == pytest.approx(0.20)
