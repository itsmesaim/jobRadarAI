"""Shared fake model for the red-team tests. No provider is ever called."""

import asyncio

from langchain_core.messages import AIMessage

from config import settings
from services import llm as llm_mod

PROMPTS: list[tuple[str, str]] = []  # (system text, human text) of every call


class Fake:
    model = "redteam-fake"
    delay = 0.0
    reply = staticmethod(lambda schema, system, human: "{}")

    def __init__(self, schema=None):
        self.schema = schema

    def with_structured_output(self, schema, **kw):
        return type(self)(schema)

    def model_copy(self, **kw):
        return self

    async def ainvoke(self, messages, **kw):
        system = "\n".join(m.content for m in messages if m.type == "system")
        human = "\n".join(m.content for m in messages if m.type == "human")
        PROMPTS.append((system, human))
        if Fake.delay:
            await asyncio.sleep(Fake.delay)
        out = Fake.reply(self.schema, system, human)
        usage = {"prompt_tokens": 1000, "completion_tokens": 500, "total_tokens": 1500}
        meta = {"token_usage": usage}
        if self.schema is None:
            return AIMessage(content=out, response_metadata=meta)
        return {
            "parsed": out if isinstance(out, self.schema) else None,
            "raw": AIMessage(content="", response_metadata=meta),
        }


def install(monkeypatch):
    """Route every model factory to Fake, with fake keys so nothing real can be billed."""
    from tests.conftest import FakeEmbeddings
    from services import rating

    PROMPTS.clear()
    Fake.delay = 0.0
    Fake.reply = staticmethod(lambda schema, system, human: "{}")
    for k in ("openai", "mistral", "anthropic", "xai", "deepseek"):
        monkeypatch.setattr(settings, f"{k}_api_key", "fake-key")
    monkeypatch.setattr(settings, "llm_provider", "openai")
    monkeypatch.setattr(settings, "rating_provider", "openai")
    monkeypatch.setattr(settings, "rating_model", "redteam-fake")
    monkeypatch.setattr(settings, "openai_model", "redteam-fake")
    monkeypatch.setattr(llm_mod, "_make_llm", lambda *a, **k: Fake())
    emb = FakeEmbeddings()

    async def none(*a, **k):
        return None

    monkeypatch.setattr(llm_mod, "get_embeddings", lambda: emb)
    monkeypatch.setattr(rating, "get_embeddings", lambda: emb)
    monkeypatch.setattr(rating, "_get_jd_embedding", none)
    llm_mod.get_llm.cache_clear()
    llm_mod.get_rating_llm.cache_clear()
