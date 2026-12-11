"""Per-provider minimum interval and Retry-After. Fake clock, no network."""

import asyncio
import types

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from config import settings
from deps import get_current_user
from routes import admin as admin_routes
from services import ai_models, provider_throttle as pt
from services.ai_models import ModelFallbackLLM


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    pt._next_slot.clear()
    sleeps = []

    async def fake_sleep(s):
        sleeps.append(round(s, 3))

    monkeypatch.setattr(pt.asyncio, "sleep", fake_sleep)
    return sleeps


class Err429(Exception):
    status_code = 429

    def __init__(self, ra=None):
        super().__init__("429 rate limit")
        self.response = types.SimpleNamespace(
            headers={"retry-after": ra} if ra is not None else {}
        )


class LLM:
    def __init__(self, fail=()):
        self.fail, self.calls = list(fail), 0

    async def ainvoke(self, *a, **k):
        self.calls += 1
        if self.fail:
            raise self.fail.pop(0)
        return "ok"


@pytest.mark.anyio
async def test_calls_are_spaced_and_off_by_default(mongo_db, clean):
    await pt.wait_turn("mistral")
    await pt.wait_turn("mistral")
    assert clean == []  # off by default, no waiting
    await pt.set_interval_ms("mistral", 1000)
    await pt.wait_turn("mistral")  # first: free slot
    await pt.wait_turn("mistral")  # second must wait ~1s (real clock barely moved)
    assert len(clean) == 1 and 0.9 <= clean[0] <= 1.0
    await pt.wait_turn("openai")  # other providers are not affected
    assert len(clean) == 1


@pytest.mark.anyio
async def test_retry_after_waits_then_retries_once(mongo_db, clean):
    llm = LLM([Err429("2")])
    w = ModelFallbackLLM(llm, None, "rating", provider="mistral")
    assert await w.ainvoke("x") == "ok" and llm.calls == 2 and 2.0 in clean


@pytest.mark.anyio
async def test_no_header_or_too_long_is_not_retried(mongo_db):
    for e in (Err429(None), Err429("120")):
        llm = LLM([e])
        w = ModelFallbackLLM(llm, None, "rating", provider="mistral")
        with pytest.raises(ai_models.ModelBusyError):
            await w.ainvoke("x")
        assert llm.calls == 1


@pytest.mark.anyio
async def test_second_429_after_wait_still_fails_cleanly(mongo_db):
    llm = LLM([Err429("1"), Err429("1")])
    w = ModelFallbackLLM(llm, None, "rating", provider="mistral")
    with pytest.raises(ai_models.ModelBusyError):
        await w.ainvoke("x")
    assert llm.calls == 2  # once more only, never a loop


def test_retry_after_parsing():
    f = lambda v: pt.retry_after_s(Err429(v))
    assert (
        f("3") == 3.0
        and f("1.5") == 1.5
        and f("Wed, 21 Oct 2026 07:28:00 GMT") is None
        and f(None) is None
    )


@pytest.mark.anyio
async def test_admin_sets_interval_validated_and_admin_only(mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "admin_email", "admin@example.com")

    def client(email):
        app = FastAPI()
        app.include_router(admin_routes.router, prefix="/adm")
        app.dependency_overrides[get_current_user] = lambda: {
            "_id": ObjectId(),
            "email": email,
        }
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        )

    async with client("admin@example.com") as c:
        r = await c.put(
            "/adm/ai-providers/mistral/throttle", json={"min_interval_ms": 1100}
        )
        assert r.json() == {"provider": "mistral", "min_interval_ms": 1100}
        assert await pt.get_interval_ms("mistral") == 1100
        rows = {
            p["provider"]: p
            for p in (await c.get("/adm/ai-providers")).json()["providers"]
        }
        assert (
            rows["mistral"]["min_interval_ms"] == 1100
            and rows["openai"]["min_interval_ms"] == 0
        )
        assert (
            await c.put(
                "/adm/ai-providers/mistral/throttle", json={"min_interval_ms": -1}
            )
        ).status_code == 422
        assert (
            await c.put(
                "/adm/ai-providers/mistral/throttle", json={"min_interval_ms": 99999}
            )
        ).status_code == 422
        assert (
            await c.put("/adm/ai-providers/nope/throttle", json={"min_interval_ms": 5})
        ).status_code == 422
    async with client("ana@example.com") as c:
        assert (
            await c.put(
                "/adm/ai-providers/mistral/throttle", json={"min_interval_ms": 5}
            )
        ).status_code == 403


@pytest.mark.anyio
async def test_default_does_nothing_and_retry_after_still_works_with_a_gap_on(
    mongo_db, clean
):
    # Default: no provider has a gap, so a call neither waits nor sleeps.
    assert await pt.get_interval_ms("mistral") == 0
    ok = LLM()
    assert (
        await ModelFallbackLLM(ok, None, "rating", provider="mistral").ainvoke("x")
        == "ok"
    )
    assert clean == [] and ok.calls == 1 and pt._next_slot == {}
    # With a gap set, a 429 carrying Retry-After still waits and retries once.
    await pt.set_interval_ms("mistral", 1000)
    llm = LLM([Err429("2")])
    assert (
        await ModelFallbackLLM(llm, None, "rating", provider="mistral").ainvoke("x")
        == "ok"
    )
    assert llm.calls == 2 and 2.0 in clean
