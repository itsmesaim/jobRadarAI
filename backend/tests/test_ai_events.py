"""Hard chat questions go to a stronger model of the SAME provider; every AI
failure and every routing decision is recorded for the admin."""

import pytest

from services import ai_events, chat_routing, job_chat
from tests.conftest import FakeStructuredLLM
from tests.test_job_chat import JOB, RATING, USER, _verdict
from services.job_chat import ChatReply


# ── classifier ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    "msg",
    ["why is my score 7?", "does this need a degree?", "what is the salary?", "thanks"],
)
def test_easy_questions_stay_on_the_default_model(msg):
    assert chat_routing.classify(msg) == []


@pytest.mark.parametrize(
    "msg",
    [
        "Help me negotiate the salary offer, I have two competing offers",
        "Compare this role with my current job and tell me the pros and cons",
        "Give me a step by step plan to switch careers into this field",
        "Why am I a bad fit? Which skill matters most? What should I learn first? How long?",
        "x " * 250,
    ],
)
def test_hard_questions_are_flagged_with_a_reason(msg):
    assert chat_routing.classify(msg)


# ── config + same-provider rule ──────────────────────────────────────────────
@pytest.mark.anyio
async def test_config_roundtrip_and_default_off(mongo_db):
    assert (await chat_routing.get_config())["enabled"] is False
    await chat_routing.save_config(
        enabled=True, strong={"OpenAI": " gpt-5.4 ", "mistral": ""}
    )
    cfg = await chat_routing.get_config()
    assert cfg == {"enabled": True, "strong": {"openai": "gpt-5.4"}}


def test_strong_target_never_changes_provider_or_repeats_model():
    cfg = {"enabled": True, "strong": {"openai": "gpt-5.4"}}
    assert chat_routing.strong_target(cfg, "openai", "gpt-5.4-nano") == "gpt-5.4"
    assert chat_routing.strong_target(cfg, "mistral", "small") is None
    assert chat_routing.strong_target(cfg, "openai", "gpt-5.4") is None
    assert (
        chat_routing.strong_target(
            {"enabled": False, "strong": cfg["strong"]}, "openai", "x"
        )
        is None
    )


# ── events ───────────────────────────────────────────────────────────────────
@pytest.mark.anyio
async def test_log_event_stores_and_never_raises(mongo_db, monkeypatch):
    await ai_events.log_event(
        "ai_failure",
        operation="cv_upload",
        user={"_id": "u1", "email": "a@b.c"},
        detail="ValueError: x" * 100,
    )
    doc = await mongo_db.ai_events.find_one({})
    assert doc["operation"] == "cv_upload" and doc["email"] == "a@b.c"
    assert len(doc["detail"]) <= 240

    def boom():
        raise RuntimeError("db down")

    monkeypatch.setattr(ai_events, "get_database", boom)
    await ai_events.log_event("ai_failure", operation="x")  # must not raise


@pytest.mark.anyio
async def test_summary_counts_by_operation(mongo_db):
    for op in ("cv_upload", "cv_upload", "chat"):
        await ai_events.log_event("ai_failure", operation=op)
    await ai_events.log_event("chat_escalated", operation="chat")
    s = await ai_events.summary(days=7)
    assert s["failures"] == 3 and s["escalations"] == 1
    assert s["by_operation"][0] == {"operation": "cv_upload", "count": 2}


# ── routing inside the chat ──────────────────────────────────────────────────
@pytest.fixture
def models(monkeypatch):
    from config import settings

    monkeypatch.setattr(settings, "llm_provider", "openai")
    asked = []
    fake = FakeStructuredLLM([])

    def make(**k):
        asked.append(k.get("model"))
        return fake

    async def no_usage(*a, **k):
        return None

    monkeypatch.setattr(job_chat, "get_rating_llm", make)
    monkeypatch.setattr(job_chat, "record_from_llm_response", no_usage)
    return asked, fake


async def _ask(msg):
    return await job_chat.reply_to_job_chat(
        job=JOB, user=USER, rating=RATING, message=msg
    )


# whichever provider the env resolves to has the same strong model
ANY_PROVIDER = {
    p: "gpt-big"
    for p in ("openai", "mistral", "deepseek", "xai", "anthropic", "ollama")
}
HARD = "Help me negotiate the salary offer, I have two competing offers and a deadline"


@pytest.mark.anyio
async def test_hard_question_uses_strong_model_and_logs_it(mongo_db, models):
    asked, fake = models
    await chat_routing.save_config(enabled=True, strong=ANY_PROVIDER)
    fake.responses = [ChatReply(reply="Here is a plan.", answers=[]), _verdict(True)]
    r = await _ask(HARD)
    assert r["reply"] == "Here is a plan." and "gpt-big" in asked
    ev = await mongo_db.ai_events.find_one({"kind": "chat_escalated"})
    assert ev["to_model"] == "gpt-big" and ev["reasons"]


@pytest.mark.anyio
async def test_easy_question_or_disabled_never_escalates(mongo_db, models):
    asked, fake = models
    await chat_routing.save_config(enabled=True, strong=ANY_PROVIDER)
    fake.responses = [ChatReply(reply="ok", answers=[]), _verdict(True)]
    await _ask("why is my score 7?")
    await chat_routing.save_config(enabled=False, strong=ANY_PROVIDER)
    fake.responses = [ChatReply(reply="ok", answers=[]), _verdict(True)]
    await _ask(HARD)
    # Replies stay on the normal model. The reply fact check may use the strong one.
    assert asked[0] is None and asked[-1] is None
    assert await mongo_db.ai_events.count_documents({"kind": "chat_escalated"}) == 0


@pytest.mark.anyio
async def test_chat_failure_is_logged_for_the_admin(mongo_db, models):
    asked, fake = models
    fake.responses = [None, None]  # nothing parses, both tries
    r = await _ask("why is my score 7?")
    assert r.get("failed")
    ev = await mongo_db.ai_events.find_one({"kind": "ai_failure"})
    assert ev["operation"] == "chat"
