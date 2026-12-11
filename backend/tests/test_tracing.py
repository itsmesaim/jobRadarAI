import os

import pytest

from services import tracing
from services.ai_models import probe_model


def test_scrub_never_carries_user_documents():
    user = {
        "_id": "u1",
        "email": "a@b.c",
        "hashed_password": "SECRETHASH",
        "cv": {"raw_text": "my phone 0123"},
    }
    out = tracing._inputs(
        {
            "user": user,
            "job": {"title": "Dev", "full_text": "long jd"},
            "note": "x" * 900,
            "make": print,
        }
    )
    flat = str(out)
    assert "SECRETHASH" not in flat and "0123" not in flat and "long jd" not in flat
    assert (
        out["user"]["_id"] == "u1"
        and "cv" in out["user"]["_keys"]
        and out["job"]["title"] == "Dev"
    )
    assert len(out["note"]) <= 200 and "make" not in out


def test_redact_hides_key_like_strings_and_caps_length():
    t = tracing.redact("bad key sk-abcdef123456 and " + "A" * 40, 100)
    assert "sk-abcdef123456" not in t and "A" * 40 not in t and len(t) <= 100


def test_apply_env_is_off_by_default_and_hide_io_is_honoured():
    from unittest import mock

    class S:
        langsmith_tracing = False

    with mock.patch.dict(os.environ, {}, clear=False):
        for k in [k for k in os.environ if k.startswith(("LANGSMITH_", "LANGCHAIN_"))]:
            del os.environ[k]
        tracing.apply_env(S())
        assert "LANGSMITH_TRACING" not in os.environ
        _hide_io_case()


def _hide_io_case():

    class T:
        langsmith_tracing = True
        langsmith_endpoint = ""
        langsmith_api_key = "k"
        langsmith_project = "p"
        langsmith_hide_io = True

    tracing.apply_env(T())
    assert (
        os.environ["LANGSMITH_TRACING"] == "true"
        and os.environ["LANGSMITH_HIDE_INPUTS"] == "true"
    )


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
