"""AUDIT P1: every Claude model failed before any request was sent. Builds the client for
every provider with a fake key, no network."""

import pytest
from pydantic import BaseModel

from config import settings
from services import llm


class Answer(BaseModel):
    ok: bool


@pytest.fixture(autouse=True)
def fake_keys(monkeypatch):
    for name in ("openai", "xai", "anthropic", "mistral", "deepseek"):
        monkeypatch.setattr(settings, f"{name}_api_key", "sk-fake")
    for name in ("ollama", "openai", "xai", "anthropic", "mistral", "deepseek"):
        monkeypatch.setattr(settings, f"{name}_model", "some-model")
    llm.get_llm.cache_clear()
    llm.get_rating_llm.cache_clear()
    yield
    llm.get_llm.cache_clear()
    llm.get_rating_llm.cache_clear()


@pytest.mark.parametrize(
    "provider", ["ollama", "openai", "xai", "anthropic", "mistral", "deepseek"]
)
def test_every_provider_builds_for_rating_and_for_packs(provider):
    assert llm.get_rating_llm(provider)
    assert llm.get_llm(provider)


@pytest.mark.parametrize(
    "model,temperature",
    [
        ("claude-haiku-4-5", 0.0),
        ("claude-sonnet-4-6", 0.0),
        ("claude-sonnet-4-5-20250929", 0.0),
        ("claude-opus-4-7", None),
        ("claude-opus-5-6", None),
        ("claude-sonnet-5", None),
        ("claude-something-new", None),
    ],
)
def test_claude_gets_a_temperature_only_where_it_is_accepted(model, temperature):
    from services.apply_pack import cold

    built = llm.get_rating_llm("anthropic", model)
    for client in (built, cold(built)):  # cold() sets temperature 0 on a copy
        sent = client._get_request_payload([("human", "hi")])
        assert sent.get("temperature") == temperature
        assert sent["max_tokens"] == 16000


@pytest.mark.parametrize(
    "model,forced", [("claude-haiku-4-5", True), ("claude-opus-5-6", False)]
)
def test_new_claude_models_are_not_forced_to_call_a_tool(model, forced):
    bound = llm.get_llm("anthropic", model).with_structured_output(
        Answer, method="function_calling"
    )
    sent = bound.first.kwargs
    assert ("tool_choice" in sent) is forced
    assert ("output_config" in sent or "output_format" in sent) is not forced


def test_the_apps_own_answer_shapes_can_be_sent_to_a_new_claude_model():
    from services import apply_pack, claim_check, rating

    built = llm.get_llm("anthropic", "claude-opus-5-6")
    shapes = [
        value
        for module in (apply_pack, claim_check, rating)
        for value in vars(module).values()
        if isinstance(value, type)
        and issubclass(value, BaseModel)
        and value.__module__ == module.__name__
    ]
    assert len(shapes) > 10
    for shape in shapes:
        built.with_structured_output(shape, method="function_calling")
