"""Embeddings always run on OpenAI, so their usage must not be billed to LLM_PROVIDER."""

import asyncio

import pytest

from services import ai_usage


def test_embedding_usage_is_billed_to_openai(monkeypatch):
    seen = {}

    async def fake(user_id, **kw):
        seen.update(kw)

    monkeypatch.setattr(ai_usage.settings, "llm_provider", "mistral")
    monkeypatch.setattr(ai_usage, "record_ai_usage", fake)
    asyncio.run(ai_usage.record_embedding_usage("u1", total_chars=400))
    assert seen["provider"] == "openai"


@pytest.mark.anyio
async def test_embeddings_cost_users_no_credits(mongo_db, monkeypatch):
    """The real cost is logged for the admin, but the user pays nothing."""
    from services import ai_credits

    async def priced(provider, model):
        return {
            "input_per_m": 0.0,
            "output_per_m": 0.0,
            "cached_input_per_m": None,
            "embedding_per_m": 0.02,
            "priced": True,
        }

    monkeypatch.setattr(ai_credits, "price_snapshot", priced)
    uid = str((await mongo_db.users.insert_one({})).inserted_id)
    await ai_usage.record_embedding_usage(uid, total_chars=6000)
    row = await mongo_db.ai_usage_log.find_one({"user_id": uid})
    assert row["credits_charged"] == 0 and row["units_charged"] == 0
    assert row["cost_usd"] > 0
