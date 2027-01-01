import pytest

from services import tracing
from services.ai_models import probe_model


def test_redact_hides_key_like_strings_and_caps_length():
    t = tracing.redact("bad key sk-abcdef123456 and " + "A" * 40, 100)
    assert "sk-abcdef123456" not in t and "A" * 40 not in t and len(t) <= 100


@pytest.mark.anyio
async def test_test_model_shows_what_was_sent_and_what_came_back(monkeypatch):
    from langchain_core.messages import AIMessage

    class Fake:
        async def ainvoke(self, msgs):
            return AIMessage(
                content="OK",
                usage_metadata={
                    "input_tokens": 5,
                    "output_tokens": 1,
                    "total_tokens": 6,
                },
            )

    monkeypatch.setattr("services.llm._make_llm", lambda *a, **k: Fake())
    r = await probe_model("openai", "m1")
    assert r["ok"] and r["sent"] == {
        "provider": "openai",
        "model": "m1",
        "prompt": "Reply with OK.",
    }
    assert (
        r["received"]["text"] == "OK"
        and r["received"]["tokens_in"] == 5
        and r["received"]["ms"] >= 0
    )

    class Bad:
        async def ainvoke(self, msgs):
            raise RuntimeError("Incorrect API key provided: sk-abcdef123456")

    monkeypatch.setattr("services.llm._make_llm", lambda *a, **k: Bad())
    r = await probe_model("openai", "m1")
    assert not r["ok"] and "sk-abcdef123456" not in str(r) and r["sent"]["prompt"]
