"""Shared model picker: user pick -> Admin default -> .env, same-provider retry
on an invalid model only, plain user messages, admin Test model."""

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI
from langchain_core.messages import AIMessage

from config import settings
from deps import get_current_user
from routes import admin as admin_routes
from services import ai_models, cv_parser, job_chat
from services.ai_models import (
    BUSY_MESSAGE,
    ModelUnavailableError,
    pick_llm,
    resolve_model_chain,
)

INVALID = "Error code: 400 - Invalid model: {m}"


class FakeLLM:
    """Raises a provider-style invalid-model error when its model is in `bad`."""

    def __init__(self, provider, model, bad, log, reply="OK"):
        self.provider, self.model, self.bad, self.log, self.reply = (
            provider,
            model,
            bad,
            log,
            reply,
        )

    def with_structured_output(self, schema, **kw):
        return self

    async def ainvoke(self, messages, **kw):
        self.log.append((self.provider, self.model))
        if self.model in self.bad:
            raise ValueError(INVALID.format(m=self.model))
        return AIMessage(content=self.reply)


def factory(bad=(), env_models=None, reply="OK"):
    """make(provider=, model=) like get_llm; model None = that provider's .env model."""
    log: list = []
    env_models = env_models or {}

    def make(provider=None, model=None):
        return FakeLLM(
            provider,
            model or env_models.get(provider, f"{provider}-env"),
            set(bad),
            log,
            reply,
        )

    return make, log


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "mistral")
    monkeypatch.setattr(settings, "rating_provider", "mistral")
    monkeypatch.setattr(settings, "rating_model", "mistral-small-latest")


async def _add(db, provider, model, purpose, default=False, active=True):
    await db.rating_models.insert_one(
        {
            "provider": provider,
            "model": model,
            "purpose": purpose,
            "is_default": default,
            "active": active,
        }
    )


# ── order ───────────────────────────────────────────────────────────────────


@pytest.mark.anyio
async def test_chain_user_then_admin_default_and_env_is_ignored_when_a_default_exists(
    mongo_db, env
):
    await _add(mongo_db, "deepseek", "ds-1", "cv_parsing")  # the user's pick
    await _add(mongo_db, "openai", "gpt-a", "cv_parsing", default=True)
    user = {"cv_parsing_provider": "deepseek", "cv_parsing_model": "ds-1"}
    assert await resolve_model_chain(user, "cv_parsing") == [
        ("deepseek", "ds-1"),
        ("openai", "gpt-a"),
    ]


@pytest.mark.anyio
async def test_no_user_pick_uses_admin_default_not_env(mongo_db, env):
    """The reported bug: no CV parsing pick, so .env was used and Admin ignored."""
    await _add(mongo_db, "openai", "gpt-a", "cv_parsing", default=True)
    make, log = factory()
    picked = await pick_llm({}, "cv_parsing", make)
    await picked.llm.ainvoke([])
    assert (picked.provider, picked.model) == ("openai", "gpt-a") and log == [
        ("openai", "gpt-a")
    ]


@pytest.mark.anyio
async def test_inactive_or_non_default_admin_rows_are_skipped(mongo_db, env):
    await _add(mongo_db, "openai", "gpt-a", "cv_parsing", default=False)
    await _add(mongo_db, "openai", "gpt-b", "cv_parsing", default=True, active=False)
    assert await resolve_model_chain({}, "cv_parsing") == [("mistral", "")]


@pytest.mark.anyio
async def test_rating_env_fallback_uses_rating_settings(mongo_db, env):
    assert await resolve_model_chain({}, "rating") == [
        ("mistral", "mistral-small-latest")
    ]


# ── invalid model ───────────────────────────────────────────────────────────


@pytest.mark.anyio
async def test_invalid_model_retries_once_same_provider(mongo_db, env):
    await _add(
        mongo_db, "mistral", "magistral-medium-2509", "cv_parsing"
    )  # the user's pick
    await _add(mongo_db, "mistral", "mistral-small-latest", "cv_parsing", default=True)
    user = {
        "cv_parsing_provider": "mistral",
        "cv_parsing_model": "magistral-medium-2509",
    }
    make, log = factory(bad={"magistral-medium-2509"})
    picked = await pick_llm(user, "cv_parsing", make)
    await picked.llm.ainvoke([])
    await picked.llm.ainvoke([])  # sticky: no second hit on the rejected model
    assert log == [
        ("mistral", "magistral-medium-2509"),
        ("mistral", "mistral-small-latest"),
        ("mistral", "mistral-small-latest"),
    ]


@pytest.mark.anyio
async def test_invalid_model_never_moves_to_another_provider(mongo_db, env):
    await _add(mongo_db, "deepseek", "gone", "cv_parsing")  # the user's pick
    await _add(mongo_db, "openai", "gpt-a", "cv_parsing", default=True)
    user = {"cv_parsing_provider": "deepseek", "cv_parsing_model": "gone"}
    make, log = factory(bad={"gone"})
    picked = await pick_llm(user, "cv_parsing", make)
    with pytest.raises(ModelUnavailableError):
        await picked.llm.ainvoke([])
    assert log == [("deepseek", "gone")]  # openai and mistral never saw the data


@pytest.mark.anyio
async def test_backup_also_invalid_gives_plain_error(mongo_db, env):
    await _add(mongo_db, "mistral", "gone", "cv_parsing")  # the user's pick
    await _add(mongo_db, "mistral", "also-gone", "cv_parsing", default=True)
    user = {"cv_parsing_provider": "mistral", "cv_parsing_model": "gone"}
    make, log = factory(bad={"gone", "also-gone"})
    picked = await pick_llm(user, "cv_parsing", make)
    with pytest.raises(ModelUnavailableError) as ei:
        await picked.llm.ainvoke([])
    assert "Settings" in str(ei.value) and "Invalid model" not in str(ei.value)
    assert len(log) == 2  # one retry only


@pytest.mark.anyio
async def test_other_errors_are_not_retried(mongo_db, env):
    await _add(mongo_db, "mistral", "m1", "cv_parsing")  # the user's pick
    await _add(mongo_db, "mistral", "mistral-small-latest", "cv_parsing", default=True)
    user = {"cv_parsing_provider": "mistral", "cv_parsing_model": "m1"}
    log: list = []

    class RateLimited(FakeLLM):
        async def ainvoke(self, messages, **kw):
            self.log.append(self.model)
            raise RuntimeError("Error code: 503 - connection reset")

    picked = await pick_llm(
        user,
        "cv_parsing",
        lambda provider=None, model=None: RateLimited(
            provider, model or "env", set(), log
        ),
    )
    with pytest.raises(RuntimeError):
        await picked.llm.ainvoke([])
    assert log == ["m1"]


@pytest.mark.anyio
async def test_missing_api_key_is_plain_error(mongo_db, env):
    def make(provider=None, model=None):
        raise ValueError("MISTRAL_API_KEY is not set")

    with pytest.raises(ModelUnavailableError):
        await pick_llm({}, "cv_parsing", make)


@pytest.mark.parametrize(
    "msg",
    [
        "Error code: 400 - Invalid model: magistral-medium-2509",
        "The model `gpt-x` does not exist or you do not have access to it.",
        "Error code: 404 - {'type': 'error', 'error': {'type': 'not_found_error', 'message': 'model: x'}}",
        "Model Not Exist",
        "model 'llama9' not found, try pulling it first",
    ],
)
def test_invalid_model_errors_detected(msg):
    assert ai_models.is_invalid_model_error(Exception(msg))


@pytest.mark.parametrize(
    "msg",
    ["Error code: 429 - rate limit", "Request timed out", "context length exceeded"],
)
def test_other_errors_not_flagged(msg):
    assert not ai_models.is_invalid_model_error(Exception(msg))


# ── user-facing paths ───────────────────────────────────────────────────────


@pytest.mark.anyio
async def test_cv_parse_invalid_model_message_is_plain(mongo_db, env, monkeypatch):
    await _add(mongo_db, "mistral", "mistral-env", "cv_parsing")  # the user's pick
    make, _ = factory(bad={"mistral-env"})
    monkeypatch.setattr(cv_parser, "get_llm", make)
    with pytest.raises(ValueError) as ei:
        await cv_parser.parse_cv_with_llm(
            "Riley\nPython developer", user={"_id": ObjectId()}
        )
    # nobody picked this model, so there is nothing for them to pick again: plain busy message
    assert str(ei.value) == BUSY_MESSAGE
    assert "Invalid model" not in str(ei.value) and "400" not in str(ei.value)
    with pytest.raises(
        ValueError
    ) as picked:  # a user who picked a model is sent to Settings
        await cv_parser.parse_cv_with_llm(
            "Riley\nPython developer",
            user={
                "_id": ObjectId(),
                "cv_parsing_provider": "mistral",
                "cv_parsing_model": "mistral-env",
            },
        )
    assert "Pick another CV parsing model in Settings" in str(picked.value)


@pytest.mark.anyio
async def test_chat_invalid_model_reply_is_plain(mongo_db, env, monkeypatch):
    make, _ = factory(bad={"mistral-small-latest"})
    monkeypatch.setattr(job_chat, "get_rating_llm", make)
    r = await job_chat.reply_to_job_chat(
        job={"title": "Dev", "company": "Acme", "full_text": "Python"},
        user={"_id": "u1", "cv": {"structured": {"name": "Riley"}}},
        rating={"score": 7},
        message="why is my score 7?",
    )
    assert r["reply"] == BUSY_MESSAGE  # default model, nobody picked it
    assert "Invalid model" not in r["reply"]
    p = await job_chat.reply_to_job_chat(
        job={"title": "Dev", "company": "Acme", "full_text": "Python"},
        user={
            "_id": "u2",
            "apply_pack_provider": "mistral",
            "apply_pack_model": "mistral-small-latest",
            "cv": {"structured": {"name": "Riley"}},
        },
        rating={"score": 7},
        message="why is my score 7?",
    )
    assert "Pick another CV + cover model in Settings" in p["reply"]


# ── admin Test model ────────────────────────────────────────────────────────


@pytest.fixture
async def admin_api(mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "admin_email", "admin@example.com")
    app = FastAPI()
    app.include_router(admin_routes.router, prefix="/adm")
    app.dependency_overrides[get_current_user] = lambda: {
        "_id": ObjectId(),
        "email": "admin@example.com",
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        yield c, mongo_db


def _fake_make_llm(bad):
    def make(provider, model, **kw):
        return FakeLLM(provider, model, set(bad), [])

    return make


@pytest.mark.anyio
async def test_admin_test_model_button(admin_api, monkeypatch):
    client, _ = admin_api
    monkeypatch.setattr("services.llm._make_llm", _fake_make_llm({"gone"}))
    ok = (
        await client.post(
            "/adm/ai-models/test", json={"provider": "mistral", "model": "good"}
        )
    ).json()
    bad = (
        await client.post(
            "/adm/ai-models/test", json={"provider": "mistral", "model": "gone"}
        )
    ).json()
    assert (ok["ok"], ok["status"], ok["error"]) == (True, "ok", "")
    assert ok["sent"]["prompt"] and "text" in ok["received"]
    assert (
        bad["ok"] is False
        and bad["error"] == "The provider does not know this model name."
    )


@pytest.mark.anyio
async def test_admin_add_rejects_invalid_model_and_stores_nothing(
    admin_api, monkeypatch
):
    from tests.conftest import flat_price

    client, db = admin_api
    monkeypatch.setattr("services.llm._make_llm", _fake_make_llm({"gone"}))
    await flat_price("mistral", "gone")  # priced, so the model test is what refuses it
    await flat_price("mistral", "good")
    r = await client.post(
        "/adm/ai-models",
        json={"provider": "mistral", "model": "gone", "purpose": "cv_parsing"},
    )
    assert r.status_code == 422 and "not added" in r.json()["detail"]
    assert await db.rating_models.count_documents({}) == 0
    r = await client.post(
        "/adm/ai-models",
        json={"provider": "mistral", "model": "good", "purpose": "cv_parsing"},
    )
    assert r.status_code == 200 and await db.rating_models.count_documents({}) == 1


@pytest.mark.anyio
async def test_admin_test_model_is_admin_only(admin_api, monkeypatch):
    client, _ = admin_api
    monkeypatch.setattr(settings, "admin_email", "someone-else@example.com")
    r = await client.post(
        "/adm/ai-models/test", json={"provider": "mistral", "model": "x"}
    )
    assert r.status_code == 403


# ── get_rating_llm: RATING_MODEL belongs to the rating provider only ────────


@pytest.fixture
def made(monkeypatch):
    import services.llm as llm_mod

    calls = []
    monkeypatch.setattr(settings, "llm_provider", "mistral")
    monkeypatch.setattr(settings, "rating_provider", "mistral")
    monkeypatch.setattr(settings, "rating_model", "mistral-rating-model")
    monkeypatch.setattr(
        llm_mod,
        "_make_llm",
        lambda p, m, **kw: calls.append((p, m)) or FakeLLM(p, m, set(), []),
    )
    llm_mod.get_rating_llm.cache_clear()
    yield llm_mod, calls
    llm_mod.get_rating_llm.cache_clear()


def test_other_provider_without_model_uses_its_own_default(made):
    llm_mod, calls = made
    llm_mod.get_rating_llm(provider="openai")
    assert calls == [
        ("openai", "")
    ]  # "" = OPENAI_MODEL inside _make_llm, never RATING_MODEL


@pytest.mark.parametrize(
    "kwargs", [{}, {"provider": "mistral"}, {"provider": "MISTRAL"}]
)
def test_rating_provider_still_gets_rating_model(made, kwargs):
    llm_mod, calls = made
    llm_mod.get_rating_llm(**kwargs)
    assert calls == [("mistral", "mistral-rating-model")]


def test_explicit_model_always_wins(made):
    llm_mod, calls = made
    llm_mod.get_rating_llm(provider="openai", model="gpt-x")
    assert calls == [("openai", "gpt-x")]
