"""What was actually paid (with VAT) and who sells each model."""

import pytest

from services import ai_billing as bill


@pytest.mark.anyio
async def test_a_euro_payment_keeps_vat_and_total_and_credits_the_net(mongo_db):
    await bill.add_topup(
        "deepseek",
        5,
        "first",
        currency="EUR",
        usd_rate=1.1,
        vat_pct=23,
        seller="Nodion",
    )
    row = (await bill.overview())["providers"][0]
    paid = row["topups"][0]
    assert (paid["amount"], paid["vat_pct"], paid["total_paid"]) == (5.0, 23.0, 6.15)
    assert (paid["currency"], paid["seller"]) == ("EUR", "Nodion")
    assert row["paid_usd"] == 5.5  # VAT is not AI credit
    assert row["paid_totals"] == {"EUR": {"net": 5.0, "vat": 1.15, "total": 6.15}}


@pytest.mark.anyio
async def test_old_and_new_payments_add_up_per_currency(mongo_db):
    await bill.add_topup("openai", 10, "plain dollars")
    await bill.add_topup("openai", 20, "", vat_pct=23)
    await mongo_db.ai_balance.update_one(
        {"_id": "openai"}, {"$push": {"topups": {"amount_usd": 3.0, "note": "old"}}}
    )
    row = (await bill.overview())["providers"][0]
    assert row["paid_totals"]["USD"] == {"net": 33.0, "vat": 4.6, "total": 37.6}


@pytest.mark.anyio
async def test_bad_receipts_are_refused(mongo_db):
    for wrong in (
        {"currency": "EUR"},  # no rate: never guess one
        {"currency": "GBP"},
        {"vat_pct": -1},
        {"vat_pct": 80},
        {"currency": "EUR", "usd_rate": 50},
    ):
        with pytest.raises(ValueError):
            await bill.add_topup("openai", 5, "", **wrong)
    assert await mongo_db.ai_balance.count_documents({}) == 0


@pytest.mark.anyio
async def test_a_price_remembers_its_seller_and_converts_euros(mongo_db):
    await bill.set_price(
        "deepseek",
        "deepseek/deepseek-v4.1-flash",
        input_per_m=0.15,
        output_per_m=0.60,
        currency="EUR",
        usd_rate=1.1,
        seller="Nodion (Verda)",
    )
    doc = await bill.price_for("deepseek", "deepseek/deepseek-v4.1-flash")
    assert doc["input_per_m"] == pytest.approx(0.165)
    assert doc["output_per_m"] == pytest.approx(0.66)
    assert doc["seller"] == "Nodion (Verda)"
