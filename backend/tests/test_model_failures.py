"""Default AI model fails (invalid model, 429): clear message, no lost credits, admin told.

A fake provider raises exactly what the real ones raise. No network, no real model.
"""

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from config import settings
from deps import get_current_user
from routes import jobs as jobs_routes
from services import ai_events, ai_models, ai_usage, model_health
from services.ai_models import (
    BUSY_MESSAGE,
    ModelBusyError,
    ModelFallbackLLM,
    ModelUnavailableError,
    is_rate_limit_error,
)


class InvalidModel(Exception):
    def __init__(self):
        super().__init__(
            "Error code: 400 - {'message': 'Invalid model: magistral-medium-2509', 'code': '1500'}"
        )


class RateLimited(Exception):
    status_code = 429

    def __init__(self):
        super().__init__(
            "Error code: 429 - {'message': 'Rate limit exceeded', 'code': '1300'}"
        )


class Fake:
    """Provider stub: raises what it is told, then answers."""

    def __init__(self, *outcomes, name="m"):
        self.outcomes, self.calls, self.model = list(outcomes), 0, name

    async def ainvoke(self, *a, **k):
        self.calls += 1
        o = self.outcomes.pop(0) if self.outcomes else "ok"
        if isinstance(o, Exception):
            raise o
        return o

    def with_structured_output(self, *a, **k):
        return self


@pytest.fixture
def events(monkeypatch):
    seen = []

    async def log_event(kind, **kw):
        seen.append((kind, kw))

    monkeypatch.setattr(ai_events, "log_event", log_event)
    return seen


def llm(primary, backup=None, picked=False):
    return ModelFallbackLLM(
        primary,
        backup,
        "apply_pack",
        None,
        picked,
        {"_id": "u1", "email": "a@example.com"},
    )


@pytest.mark.anyio
async def test_default_model_invalid_gives_the_friendly_message_and_alerts_admin(
    events,
):
    with pytest.raises(ModelUnavailableError) as e:
        await llm(Fake(InvalidModel())).ainvoke("x")
    assert str(e.value) == BUSY_MESSAGE and "Settings" not in str(e.value)
    assert (
        len(events) == 1
        and events[0][0] == "ai_failure"
        and "default model rejected" in events[0][1]["detail"]
    )


@pytest.mark.anyio
async def test_a_user_who_picked_a_model_still_gets_the_settings_wording(events):
    with pytest.raises(ModelUnavailableError) as e:
        await llm(Fake(InvalidModel()), picked=True).ainvoke("x")
    assert "Pick another" in str(e.value) and "Settings" in str(e.value)
    assert "picked model rejected" in events[0][1]["detail"]


@pytest.mark.anyio
async def test_a_429_that_survives_retries_tries_the_same_provider_backup_once():
    primary, backup = Fake(RateLimited()), Fake("from backup", "from backup", name="b")
    wrapper = llm(primary, backup)
    assert await wrapper.ainvoke("x") == "from backup"
    assert (primary.calls, backup.calls) == (1, 1)
    assert await wrapper.ainvoke("y") == "from backup"  # sticky for the run
    assert primary.calls == 1


@pytest.mark.anyio
@pytest.mark.parametrize("picked", [False, True])
async def test_429_on_both_models_shows_the_busy_message_for_everyone(events, picked):
    primary, backup = Fake(RateLimited()), Fake(RateLimited(), name="b")
    with pytest.raises(ModelBusyError) as e:
        await llm(primary, backup, picked).ainvoke("x")
    assert str(e.value) == BUSY_MESSAGE and (primary.calls, backup.calls) == (1, 1)
    assert len(events) == 1 and "rate limited (429)" in events[0][1]["detail"]


@pytest.mark.anyio
async def test_429_with_no_backup_is_the_busy_message_and_not_retried_forever():
    p = Fake(RateLimited())
    with pytest.raises(ModelBusyError):
        await llm(p).ainvoke("x")
    assert p.calls == 1


@pytest.mark.anyio
async def test_invalid_then_429_on_the_backup_still_ends_in_the_busy_message():
    with pytest.raises(ModelBusyError):
        await llm(Fake(InvalidModel()), Fake(RateLimited(), name="b")).ainvoke("x")


@pytest.mark.anyio
async def test_the_alert_is_logged_once_per_run_and_other_errors_pass_through(events):
    w = llm(Fake(InvalidModel(), InvalidModel()))
    for _ in range(2):
        with pytest.raises(ModelUnavailableError):
            await w.ainvoke("x")
    assert len(events) == 1
    with pytest.raises(KeyError):
        await llm(Fake(KeyError("boom"))).ainvoke("x")


@pytest.mark.anyio
async def test_a_failing_alert_log_never_hides_the_friendly_message(monkeypatch):
    async def boom(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(ai_events, "log_event", boom)
    with pytest.raises(ModelUnavailableError) as e:
        await llm(Fake(InvalidModel())).ainvoke("x")
    assert str(e.value) == BUSY_MESSAGE


def test_rate_limit_detection():
    assert is_rate_limit_error(RateLimited()) and is_rate_limit_error(
        Exception("HTTP 429 Too Many Requests")
    )
    assert not is_rate_limit_error(InvalidModel()) and not is_rate_limit_error(
        Exception("timeout")
    )


@pytest.mark.anyio
async def test_pick_llm_marks_whether_the_user_picked(monkeypatch):
    async def chain(user, purpose):
        return [("mistral", "default-model")]

    monkeypatch.setattr(ai_models, "resolve_model_chain", chain)
    make = lambda provider, model=None: Fake(
        InvalidModel(), name=model or "x"
    )  # noqa: E731
    new = await ai_models.pick_llm({"_id": "n"}, "apply_pack", make)
    picked = await ai_models.pick_llm(
        {"_id": "p", "apply_pack_provider": "mistral"}, "apply_pack", make
    )
    with pytest.raises(ModelUnavailableError) as e1:
        await new.llm.ainvoke("x")
    with pytest.raises(ModelUnavailableError) as e2:
        await picked.llm.ainvoke("x")
    assert str(e1.value) == BUSY_MESSAGE and "Pick another" in str(e2.value)


# ── refund ────────────────────────────────────────────────────────────────────────────


@pytest.fixture
async def usage_user(mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "free_daily_token_limit", 100000)
    monkeypatch.setattr(settings, "free_monthly_token_limit", 0)
    from services import ai_billing

    async def no_spend(*a, **k):
        return None

    monkeypatch.setattr(ai_billing, "record_spend", no_spend)
    doc = {
        "_id": ObjectId(),
        "email": "tester@example.com",
        "credits_topup": {"tokens": 5000, "used": 0},
    }
    await mongo_db.users.insert_one(doc)
    return doc


async def _tokens(db, user):
    u = await db.users.find_one({"_id": user["_id"]})
    use = u.get("usage", {})
    return (
        use.get("ai", {}).get("total_tokens", 0),
        use.get("ai_daily", {}).get("total_tokens", 0),
        use.get("ai_month", {}).get("total_tokens", 0),
        use.get("ai", {}).get("llm_calls", 0),
        u.get("credits_topup", {}).get("used", 0),
    )


@pytest.mark.anyio
async def test_refund_gives_back_exactly_what_the_failed_job_charged(
    usage_user, mongo_db
):
    from tests.conftest import flat_price

    await flat_price("p", "m")  # 1000 tokens = 1 credit
    uid = str(usage_user["_id"])
    await ai_usage.record_ai_usage(
        uid,
        operation="chat",
        provider="p",
        model="m",
        prompt_tokens=300,
        completion_tokens=100,
    )
    before = await _tokens(mongo_db, usage_user)
    ledger = ai_usage.start_ledger()
    for _ in range(2):  # draft + ATS step
        await ai_usage.record_ai_usage(
            uid,
            operation="apply_pack",
            provider="p",
            model="m",
            prompt_tokens=1000,
            completion_tokens=500,
        )
    assert (await _tokens(mongo_db, usage_user))[0] == before[
        0
    ] + 4000  # 2 calls x 2 credits
    assert await ai_usage.refund_ai_usage(uid, ledger) == 4  # credits
    assert (
        await _tokens(mongo_db, usage_user) == before
    )  # the earlier chat charge is untouched
    assert (
        await ai_usage.refund_ai_usage(uid, ledger) == 0
    )  # a second refund gives nothing back


@pytest.mark.anyio
async def test_refund_also_returns_topup_credits_and_never_goes_below_zero(
    usage_user, mongo_db, monkeypatch
):
    from tests.conftest import flat_price

    await flat_price("p", "m")
    uid = str(usage_user["_id"])
    monkeypatch.setattr(
        settings, "free_daily_token_limit", 1000
    )  # the free part runs out, so top-up is charged
    ledger = ai_usage.start_ledger()
    await ai_usage.record_ai_usage(
        uid,
        operation="apply_pack",
        provider="p",
        model="m",
        prompt_tokens=1500,
        completion_tokens=500,
    )
    assert (await _tokens(mongo_db, usage_user))[4] > 0
    await mongo_db.users.update_one(
        {"_id": usage_user["_id"]}, {"$set": {"usage.ai_daily.total_tokens": 100}}
    )  # day rolled over
    await ai_usage.refund_ai_usage(uid, ledger)
    t = await _tokens(mongo_db, usage_user)
    assert t[4] == 0 and t[1] == 0 and t[0] == 0 and t[2] == 0


# ── route: a pack that dies at the ATS step costs the user nothing ────────────────────


@pytest.mark.anyio
@pytest.mark.parametrize("exc", [InvalidModel(), RateLimited()])
async def test_a_pack_that_ends_in_error_refunds_tokens_and_quota(
    usage_user, mongo_db, monkeypatch, exc
):
    from tests.conftest import flat_price

    await flat_price("p", "m")
    uid = str(usage_user["_id"])
    bid = uid
    job = await mongo_db.jobs.insert_one(
        {
            "crawled_by": bid,
            "title": "Backend Developer",
            "company": "Acme",
            "url": "https://x.test/1",
            "full_text": "Backend developer role. " * 60,
            "ratings": {bid: {"score": 8, "verdict": "ok"}},
        }
    )
    await mongo_db.users.update_one(
        {"_id": usage_user["_id"]},
        {"$set": {"cv": {"raw_text": "cv", "structured": {"name": "A"}}}},
    )

    async def fake_stream(*a, **k):
        # the draft step finished and was charged, then the ATS step's model failed
        await ai_usage.record_ai_usage(
            bid,
            operation="apply_pack",
            provider="p",
            model="m",
            prompt_tokens=2000,
            completion_tokens=800,
        )
        yield "stage", {"stage": "drafting", "messages": []}
        try:
            await llm(Fake(exc)).ainvoke("x")
        finally:
            pass

    monkeypatch.setattr(jobs_routes, "generate_apply_pack_stream", fake_stream)
    app = FastAPI()
    app.include_router(jobs_routes.router)

    async def current():
        return await mongo_db.users.find_one({"_id": usage_user["_id"]})

    app.dependency_overrides[get_current_user] = current
    before = await _tokens(mongo_db, usage_user)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        r = await c.get(f"/jobs/{job.inserted_id}/apply-pack")
    assert BUSY_MESSAGE in r.text and "event: error" in r.text
    assert (
        await _tokens(mongo_db, usage_user) == before
    )  # tokens, calls and top-up all back
    ev = await mongo_db.ai_events.find_one({"detail": {"$regex": "refunded"}})
    assert ev and "refunded 3 credits" in ev["detail"]


# ── startup probe ─────────────────────────────────────────────────────────────────────


@pytest.mark.anyio
async def test_probe_reports_invalid_and_rate_limited_defaults_without_charging_anyone(
    monkeypatch, caplog
):
    async def chain(user, purpose):
        return (
            [("mistral", "magistral-medium-2509")]
            if purpose != "cv_parsing"
            else [("mistral", "")]
        )

    monkeypatch.setattr(model_health, "resolve_model_chain", chain)
    called = []

    async def fake_probe(provider, model):
        called.append((provider, model))
        return (
            {"ok": False, "error": "The provider does not know this model name."}
            if model
            else {"ok": False, "error": "The provider is rate limiting this key (429)."}
        )

    recorded = []

    async def spy(*a, **k):
        recorded.append(a)

    monkeypatch.setattr(ai_usage, "record_ai_usage", spy)
    with caplog.at_level("WARNING", logger="jobradar.models"):
        health = await model_health.check_default_models(probe=fake_probe)
    assert len(called) == 2  # rating + apply_pack share one probe
    assert [r["ok"] for r in health["results"]] == [
        False,
        False,
        False,
        False,
    ] and health["checked_at"]
    assert any("STARTUP WARNING" in m for m in caplog.messages) and recorded == []


@pytest.mark.anyio
async def test_probe_never_raises_even_when_everything_breaks(monkeypatch):
    async def broken(user, purpose):
        raise RuntimeError("db down")

    monkeypatch.setattr(model_health, "resolve_model_chain", broken)
    assert (await model_health.check_default_models(probe=None))["results"] == []

    async def chain(user, purpose):
        return [("mistral", "m")]

    async def slow_boom(provider, model):
        raise TimeoutError()

    monkeypatch.setattr(model_health, "resolve_model_chain", chain)
    h = await model_health.check_default_models(probe=slow_boom)
    assert all(not r["ok"] and "Probe failed" in r["error"] for r in h["results"])


@pytest.mark.anyio
async def test_startup_schedules_the_probe_without_blocking_or_crashing(monkeypatch):
    started = []

    async def fake_check(*a, **k):
        started.append(1)
        raise RuntimeError("provider down")  # a crashing probe must not escape

    monkeypatch.setattr(model_health, "check_default_models", fake_check)
    from services import pdf_compile

    monkeypatch.setattr(
        pdf_compile, "sandbox_selfcheck", lambda: {"ok": True, "error": ""}
    )
    model_health.start_background_check()
    import asyncio

    await asyncio.sleep(0.05)
    assert started == [1]


@pytest.mark.anyio
async def test_probe_model_names_a_429_and_an_invalid_model(monkeypatch):
    import services.llm as llm_mod

    class P:
        def __init__(self, exc):
            self.exc = exc

        async def ainvoke(self, *a, **k):
            raise self.exc

    for exc, expect in (
        (InvalidModel(), "does not know"),
        (RateLimited(), "rate limiting"),
    ):
        monkeypatch.setattr(llm_mod, "_make_llm", lambda *a, _e=exc, **k: P(_e))
        res = await ai_models.probe_model("mistral", "m")
        assert res["ok"] is False and expect in res["error"]


@pytest.mark.anyio
async def test_admin_model_health_route_is_admin_only(monkeypatch):
    from routes import admin as admin_routes

    monkeypatch.setattr(settings, "admin_email", "admin@example.com")
    model_health.HEALTH.update(
        checked_at="now", results=[{"purpose": "rating", "ok": False}]
    )
    app = FastAPI()
    app.include_router(admin_routes.router)
    who = {"u": {"_id": "1", "email": "user@example.com"}}

    async def current():
        return who["u"]

    app.dependency_overrides[get_current_user] = current
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        assert (await c.get("/model-health")).status_code == 403
        who["u"] = {"_id": "2", "email": "admin@example.com"}
        r = await c.get("/model-health")
    assert r.status_code == 200 and r.json()["results"][0]["ok"] is False


@pytest.mark.anyio
async def test_a_recorded_failure_names_the_provider(events):
    broken = ModelFallbackLLM(
        Fake(InvalidModel(), name="m1"), None, "apply_pack", None, False, {}, "openai"
    )
    with pytest.raises(ModelUnavailableError):
        await broken.ainvoke("hi")
    assert events[0][1]["provider"] == "openai" and events[0][1]["model"] == "m1"
