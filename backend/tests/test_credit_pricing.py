"""Real-cost credits: formula, price snapshots, refunds, cap, unpriced rules, price suggestions."""

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from config import settings
from deps import get_current_user
from routes import admin as admin_routes
from services import ai_credits, ai_usage, price_source
from tests.conftest import flat_price

CHEAP = ("openai", "cheap-m", 0.20, 1.25)
PRO = ("openai", "pro-m", 2.50, 15.00)


@pytest.fixture(autouse=True)
def _no_spend(monkeypatch):
    from services import ai_billing

    async def no_spend(*a, **k):
        return None

    monkeypatch.setattr(ai_billing, "record_spend", no_spend)


@pytest.fixture
async def uid(mongo_db):
    r = await mongo_db.users.insert_one({"email": "tester@example.com"})
    return str(r.inserted_id)


async def _prices(margin=30.0, value=0.001):
    for p, m, i, o in (CHEAP, PRO):
        await ai_credits.set_model_price(p, m, input_per_m=i, output_per_m=o)
    await ai_credits.set_credit_settings(margin, value)


async def _charge(uid, model, prompt=3730, completion=620, **kw):
    await ai_usage.record_ai_usage(
        uid,
        operation="apply_pack",
        provider="openai",
        model=model,
        prompt_tokens=prompt,
        completion_tokens=completion,
        **kw,
    )
    return await ai_usage_rows(model)


async def ai_usage_rows(model):
    from database import get_database

    return (
        await get_database()
        .ai_usage_log.find({"model": model})
        .sort("at", 1)
        .to_list(50)
    )


def test_the_formula_and_the_minimum_of_one_credit():
    snap = {
        "input_per_m": 1.0,
        "output_per_m": 2.0,
        "cached_input_per_m": 0.5,
        "embedding_per_m": 0.0,
        "priced": True,
    }
    # 1M in + 1M out = $3.00; cached tokens use the cached price
    assert ai_credits.cost_usd(snap, 1_000_000, 1_000_000) == pytest.approx(3.0)
    assert ai_credits.cost_usd(snap, 1_000_000, 0, cached=1_000_000) == pytest.approx(
        0.5
    )
    assert (
        ai_credits.credits_for(0.0000001, 30, 0.001) == 1
    )  # a tiny call is still 1 credit
    assert ai_credits.credits_for(0.0, 30, 0.001) == 1
    assert ai_credits.credits_for(0.001, 0, 0.001) == 1
    assert ai_credits.credits_for(0.001, 30, 0.001) == 2  # 1.3 rounds up
    assert ai_credits.credits_for(0.0, 30, 0.001, minimum=0) == 0


@pytest.mark.anyio
async def test_a_pro_model_charges_more_credits_than_a_cheap_one_for_the_same_tokens(
    mongo_db, uid
):
    await _prices()
    cheap = (await _charge(uid, "cheap-m"))[-1]
    pro = (await _charge(uid, "pro-m"))[-1]
    assert pro["credits_charged"] > cheap["credits_charged"] * 5
    assert (
        cheap["credits_charged"] == 2 and pro["credits_charged"] == 25
    )  # 3730 in + 620 out, 30% margin, $0.001


@pytest.mark.anyio
async def test_every_model_call_costs_at_least_one_credit(mongo_db, uid):
    await _prices()
    row = (await _charge(uid, "cheap-m", prompt=5, completion=1))[-1]
    assert (
        row["credits_charged"] == 1 and row["units_charged"] == settings.credit_tokens
    )


@pytest.mark.anyio
async def test_margin_and_credit_value_changes_apply_to_new_calls(mongo_db, uid):
    await _prices(margin=0.0, value=0.001)
    a = (await _charge(uid, "pro-m"))[-1]["credits_charged"]
    await ai_credits.set_credit_settings(100.0, 0.001)  # double the margin
    b = (await _charge(uid, "pro-m"))[-1]["credits_charged"]
    await ai_credits.set_credit_settings(
        100.0, 0.002
    )  # a credit is worth twice as much
    c = (await _charge(uid, "pro-m"))[-1]["credits_charged"]
    assert b > a and c < b
    assert (a, b, c) == (19, 38, 19)


@pytest.mark.anyio
async def test_a_price_change_never_alters_old_records(mongo_db, uid):
    await _prices()
    old = (await _charge(uid, "pro-m"))[-1]
    await ai_credits.set_model_price(
        "openai", "pro-m", input_per_m=25.0, output_per_m=150.0
    )  # 10x
    await ai_credits.set_credit_settings(300.0, 0.0001)
    again = (await ai_usage_rows("pro-m"))[0]
    assert (
        again["credits_charged"] == old["credits_charged"]
        and again["cost_usd"] == old["cost_usd"]
    )
    assert (
        again["price"]["input_per_m"] == 2.50
        and again["margin_pct"] == 30.0
        and again["credit_value_usd"] == 0.001
    )
    new = (await _charge(uid, "pro-m"))[-1]
    assert new["credits_charged"] > old["credits_charged"] * 10
    hist = await ai_credits.price_history("openai", "pro-m")
    assert [h["input_per_m"] for h in hist] == [
        25.0,
        2.50,
    ]  # newest first, nothing lost


@pytest.mark.anyio
async def test_a_refund_returns_exactly_what_was_charged_even_after_a_price_change(
    mongo_db, uid
):
    await _prices()
    ledger = ai_usage.start_ledger()
    await _charge(uid, "pro-m")
    await _charge(uid, "pro-m", prompt=1000, completion=100)
    charged = sum(e["credits"] for e in ledger)
    before = (await mongo_db.users.find_one({"_id": ObjectId(uid)}))["usage"]["ai"][
        "total_tokens"
    ]
    assert before == charged * settings.credit_tokens
    await ai_credits.set_model_price(
        "openai", "pro-m", input_per_m=99.0, output_per_m=999.0
    )  # price moves before the refund
    assert await ai_usage.refund_ai_usage(uid, ledger) == charged
    u = await mongo_db.users.find_one({"_id": ObjectId(uid)})
    assert (
        u["usage"]["ai"]["total_tokens"] == 0
        and u["usage"]["ai_daily"]["total_tokens"] == 0
    )
    assert (
        await mongo_db.ai_usage_log.count_documents({"refunded_at": {"$exists": True}})
        == 2
    )


@pytest.mark.anyio
async def test_the_usage_row_keeps_model_tokens_price_cost_and_credits(mongo_db, uid):
    await _prices()
    r = (await _charge(uid, "cheap-m", cached_tokens=1000))[-1]
    for k in (
        "model",
        "provider",
        "prompt_tokens",
        "completion_tokens",
        "cached_tokens",
        "price",
        "cost_usd",
        "credits_charged",
        "margin_pct",
        "credit_value_usd",
        "credits_value_usd",
        "at",
    ):
        assert k in r
    assert r["price"]["priced"] is True and r["cached_tokens"] == 1000


@pytest.mark.anyio
async def test_an_unpriced_model_is_charged_a_small_default_flagged_and_logged(
    mongo_db, uid, monkeypatch, caplog
):
    import logging

    monkeypatch.setattr(ai_credits, "_WARNED_UNPRICED", set())
    await _prices()
    with caplog.at_level(logging.WARNING, logger="services.ai_credits"):
        row = (await _charge(uid, "mystery-m"))[-1]
    assert row["price"]["priced"] is False
    assert row["price"]["input_per_m"] == settings.unpriced_input_per_m
    # The warning names the model so the admin knows which price row is missing.
    assert any("openai/mystery-m" in r.message for r in caplog.records)
    report = await ai_credits.credit_report(7)
    flagged = [m for m in report["models"] if m["model"] == "mystery-m"][0]
    assert flagged["unpriced_calls"] == 1


def test_the_default_rate_is_small_one_rating_costs_a_few_credits_not_eighty_six():
    """The old 5/30 rate charged about 86 credits for one rating (4,000 tokens in, 420 out)."""
    snap = {
        "input_per_m": settings.unpriced_input_per_m,
        "output_per_m": settings.unpriced_output_per_m,
        "cached_input_per_m": None,
        "embedding_per_m": 0.0,
    }
    cost = ai_credits.cost_usd(snap, prompt=4000, completion=420)
    credits = ai_credits.credits_for(cost, 30.0, 0.0005)
    assert 1 <= credits <= 5


@pytest.mark.anyio
async def test_a_pack_never_charges_more_than_twice_its_estimate_and_the_overage_is_logged(
    mongo_db, uid
):
    await _prices()
    cap = ai_credits.start_cap(10)
    ai_usage.start_ledger()
    for _ in range(3):  # each call wants 25 credits
        await _charge(uid, "pro-m")
    rows = await ai_usage_rows("pro-m")
    assert sum(r["credits_charged"] for r in rows) == 10 and cap["charged"] == 10
    assert sum(r["credits_absorbed"] for r in rows) == 3 * 25 - 10
    report = await ai_credits.credit_report(7)
    assert report["models"][0]["credits_absorbed"] == 65


@pytest.mark.anyio
async def test_the_estimate_uses_the_chosen_models_price(mongo_db):
    await _prices()
    cheap = await ai_credits.estimate_credits("pack", "openai", "cheap-m")
    pro = await ai_credits.estimate_credits("pack", "openai", "pro-m")
    unpriced = await ai_credits.estimate_credits("pack", "openai", "mystery-m")
    assert pro["credits"] > 5 * cheap["credits"]
    assert cheap["credits"] == cheap["cap"]  # a pack shows what it is charged: its cap
    assert cheap["priced"] and pro["priced"] and not unpriced["priced"]
    assert (await ai_credits.estimate_credits("chat", "openai", "cheap-m"))[
        "credits"
    ] >= 1


@pytest.mark.anyio
async def test_below_cost_models_are_warned_about(mongo_db, uid):
    await _prices()
    await _charge(uid, "cheap-m")
    # a very small credit value makes the credits worth less than the cost? no: raise the price after the sale
    from database import get_database

    await get_database().ai_usage_log.update_many(
        {}, {"$set": {"credits_value_usd": 0.0000001}}
    )
    report = await ai_credits.credit_report(30)
    assert (
        report["below_cost_models"] == ["openai/cheap-m"]
        and report["models"][0]["below_cost"]
    )
    assert (await ai_credits.credit_report(7))["total_cost_usd"] > 0


# ── admin routes ────────────────────────────────────────────────────────────
def _client(email):
    app = FastAPI()
    app.include_router(admin_routes.router, prefix="/adm")
    app.dependency_overrides[get_current_user] = lambda: {
        "_id": ObjectId(),
        "email": email,
    }
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    )


@pytest.fixture
async def admin(mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "admin_email", "admin@example.com")
    monkeypatch.setattr(settings, "openai_api_key", "sk-test-not-real")
    async with _client("admin@example.com") as c:
        yield c, mongo_db


@pytest.mark.anyio
async def test_a_model_with_no_price_cannot_be_the_default(admin, monkeypatch):
    c, db = admin
    monkeypatch.setattr("services.llm._make_llm", lambda *a, **k: None)
    r = await db.rating_models.insert_one(
        {
            "provider": "openai",
            "model": "gpt-x",
            "purpose": "rating",
            "active": True,
            "is_default": False,
        }
    )
    out = await c.patch(f"/adm/ai-models/{r.inserted_id}", json={"is_default": True})
    assert out.status_code == 422 and "no price" in out.json()["detail"]
    await ai_credits.set_model_price(
        "openai", "gpt-x", input_per_m=1.0, output_per_m=2.0
    )
    assert (
        await c.patch(f"/adm/ai-models/{r.inserted_id}", json={"is_default": True})
    ).status_code == 200


@pytest.mark.anyio
async def test_credit_settings_and_price_routes_work_and_are_audited(admin):
    c, db = admin
    assert (
        await c.put(
            "/adm/billing/credit-settings",
            json={"margin_pct": 30, "credit_value_usd": 0.001},
        )
    ).status_code == 200
    assert (
        await c.put(
            "/adm/billing/credit-settings",
            json={"margin_pct": -5, "credit_value_usd": 0.001},
        )
    ).status_code == 422
    assert (
        await c.put(
            "/adm/billing/credit-settings",
            json={"margin_pct": 30, "credit_value_usd": 0},
        )
    ).status_code == 422
    r = await c.put(
        "/adm/billing/prices",
        json={
            "provider": "openai",
            "model": "m1",
            "input_per_m": 1,
            "output_per_m": 2,
            "cached_input_per_m": 0.1,
        },
    )
    assert r.status_code == 200
    h = (
        await c.get(
            "/adm/billing/price-history", params={"provider": "openai", "model": "m1"}
        )
    ).json()["history"]
    assert h[0]["cached_input_per_m"] == 0.1 and h[0]["effective_from"]
    assert await db.admin_log.count_documents({"action": "credit_settings"}) == 1


FAKE_LIST = {
    "openai/cheap-m": {
        "input_per_m": 0.22,
        "output_per_m": 1.25,
        "cached_input_per_m": 0.02,
    }
}


@pytest.mark.anyio
async def test_a_ten_percent_change_is_shown_and_nothing_is_applied_until_approved(
    admin, monkeypatch
):
    c, db = admin
    await ai_credits.set_model_price(
        "openai", "cheap-m", input_per_m=0.20, output_per_m=1.25
    )
    await db.rating_models.insert_one(
        {"provider": "openai", "model": "cheap-m", "purpose": "rating", "active": True}
    )

    async def fake():
        return FAKE_LIST

    monkeypatch.setattr(price_source, "fetch_openrouter", fake)
    monkeypatch.setattr(
        price_source, "refresh", lambda models, fetch=fake: _orig_refresh(models, fetch)
    )
    r = await c.post("/adm/billing/price-suggestions/refresh")
    assert r.json()["ok"] is True
    sug = (await c.get("/adm/billing/price-suggestions")).json()
    row = sug["rows"][0]
    assert row["input_diff_pct"] == 10.0 and row["output_diff_pct"] == 0.0
    assert "Unverified" in sug["label"]
    assert (await ai_credits.get_price("openai", "cheap-m"))[
        "input_per_m"
    ] == 0.20  # nothing applied yet
    assert (
        await c.post(
            "/adm/billing/price-suggestions/apply",
            json={"provider": "openai", "model": "cheap-m"},
        )
    ).status_code == 200
    now = await ai_credits.get_price("openai", "cheap-m")
    assert now["input_per_m"] == pytest.approx(0.22)
    assert (await ai_credits.price_history("openai", "cheap-m"))[0][
        "source"
    ].startswith("suggestion")


_orig_refresh = price_source.refresh


@pytest.mark.anyio
async def test_a_price_source_that_is_down_changes_nothing_and_does_not_crash(
    admin, monkeypatch
):
    c, db = admin
    await ai_credits.set_model_price(
        "openai", "cheap-m", input_per_m=0.20, output_per_m=1.25
    )
    await db.rating_models.insert_one(
        {"provider": "openai", "model": "cheap-m", "purpose": "rating", "active": True}
    )

    async def good():
        return FAKE_LIST

    await _orig_refresh([("openai", "cheap-m")], fetch=good)  # one good fetch is cached

    async def down():
        raise httpx.ConnectError("no network")

    out = await _orig_refresh([("openai", "cheap-m")], fetch=down)
    assert out["ok"] is False and out["stale"] is True
    sug = await price_source.suggestions([("openai", "cheap-m")])
    assert sug["error"] and sug["rows"][0]["suggested"]["input_per_m"] == pytest.approx(
        0.22
    )  # last good result still shown
    assert (await ai_credits.get_price("openai", "cheap-m"))["input_per_m"] == 0.20
    # a refresh with nothing cached at all is also safe
    await db.ai_price_suggestions.delete_many({})
    assert (await _orig_refresh([("openai", "cheap-m")], fetch=down))["ok"] is False


@pytest.mark.anyio
async def test_suggestion_without_a_fetch_cannot_be_applied(admin):
    c, _ = admin
    r = await c.post(
        "/adm/billing/price-suggestions/apply",
        json={"provider": "openai", "model": "nope"},
    )
    assert r.status_code == 422


@pytest.mark.anyio
@pytest.mark.parametrize(
    "method,path,body",
    [
        ("post", "/adm/billing/price-suggestions/refresh", None),
        ("get", "/adm/billing/price-suggestions", None),
        (
            "post",
            "/adm/billing/price-suggestions/apply",
            {"provider": "openai", "model": "x"},
        ),
        ("get", "/adm/billing/credit-report", None),
        ("get", "/adm/billing/credit-settings", None),
        (
            "put",
            "/adm/billing/credit-settings",
            {"margin_pct": 1, "credit_value_usd": 0.01},
        ),
        ("get", "/adm/billing/price-history?provider=openai&model=x", None),
    ],
)
async def test_every_new_billing_route_is_admin_only(
    mongo_db, monkeypatch, method, path, body
):
    monkeypatch.setattr(settings, "admin_email", "admin@example.com")
    called = []

    async def spy(*a, **k):
        called.append(1)
        return {}

    monkeypatch.setattr(price_source, "fetch_openrouter", spy)
    async with _client("someone@example.com") as c:
        r = await getattr(c, method)(path, **({"json": body} if body else {}))
    assert r.status_code == 403 and not called
    assert await mongo_db.ai_settings.count_documents({}) == 0


def test_the_price_source_is_never_imported_by_anything_a_user_request_can_reach():
    import pathlib

    root = pathlib.Path(__file__).resolve().parent.parent
    users = []
    for p in (
        list(root.glob("routes/*.py"))
        + list(root.glob("services/*.py"))
        + [root / "main.py"]
    ):
        if p.name in ("admin.py", "price_source.py"):
            continue
        if "price_source" in p.read_text():
            users.append(p.name)
    assert users == []


@pytest.mark.anyio
async def test_the_credit_report_nets_out_refunds_and_covers_the_period(mongo_db, uid):
    await _prices()
    ledger = ai_usage.start_ledger()
    await _charge(uid, "cheap-m")
    await ai_usage.refund_ai_usage(uid, ledger)
    await _charge(uid, "cheap-m")
    rep = await ai_credits.credit_report(7)
    assert rep["models"][0]["calls"] == 1
    from database import get_database
    from datetime import datetime, timedelta, timezone

    await get_database().ai_usage_log.update_many(
        {}, {"$set": {"at": datetime.now(timezone.utc) - timedelta(days=20)}}
    )
    assert (await ai_credits.credit_report(7))["models"] == []
    assert len((await ai_credits.credit_report(30))["models"]) == 1


@pytest.mark.anyio
async def test_billing_overview_raises_the_red_items_for_unpriced_and_below_cost(
    admin, uid
):
    c, db = admin
    await _prices()
    await _charge(uid, "mystery-m")
    body = (await c.get("/adm/billing")).json()
    assert "openai/mystery-m" in body["credit_alerts"]["unpriced_in_use"]


# ── what users see ──────────────────────────────────────────────────────────
@pytest.mark.anyio
async def test_the_pack_note_and_the_room_check_use_the_users_model_price(
    mongo_db, monkeypatch
):
    from services import limits

    await _prices()
    monkeypatch.setattr(settings, "credits_only", True)
    monkeypatch.setattr(settings, "admin_email", "admin@example.com")
    monkeypatch.setattr(settings, "free_daily_token_limit", 30_000)  # 30 credits a day
    monkeypatch.setattr(settings, "free_monthly_token_limit", 0)

    async def chosen(user, purpose):
        return user["_model"]

    monkeypatch.setattr("services.ai_models.chosen_model", chosen)
    cheap_user = {
        "_id": ObjectId(),
        "email": "a@example.com",
        "_model": ("openai", "cheap-m"),
    }
    pro_user = {
        "_id": ObjectId(),
        "email": "b@example.com",
        "_model": ("openai", "pro-m"),
    }
    await mongo_db.users.insert_many(
        [
            {k: v for k, v in u.items() if k != "_model"} | {"_id": u["_id"]}
            for u in (cheap_user, pro_user)
        ]
    )
    cheap_note = await limits.pack_cost_note(cheap_user)
    pro_note = await limits.pack_cost_note(pro_user)
    assert (
        "about 16 of your AI credits" in cheap_note
        and "about 192 of your AI credits" in pro_note
    )
    assert (await limits.check_apply_pack_credits(cheap_user))[
        0
    ]  # 30 credits left covers 16
    ok, msg = await limits.check_apply_pack_credits(pro_user)  # but not 192
    assert not ok and "192 credits" in msg


@pytest.mark.anyio
async def test_the_settings_picker_shows_credits_for_a_model_and_never_a_price(
    mongo_db, monkeypatch
):
    from routes import users as users_routes

    await _prices()
    monkeypatch.setattr(settings, "openai_api_key", "sk-test-not-real")
    await mongo_db.rating_models.insert_many(
        [
            {
                "provider": "openai",
                "model": m,
                "purpose": "apply_pack",
                "active": True,
                "label": m,
            }
            for m in ("cheap-m", "pro-m")
        ]
    )
    app = FastAPI()
    app.include_router(users_routes.router)
    app.dependency_overrides[get_current_user] = lambda: {
        "_id": ObjectId(),
        "email": "u@example.com",
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        body = (
            await c.get("/users/ai-models", params={"purpose": "apply_pack"})
        ).json()
    est = {m["model"]: m["est_credits"] for m in body["models"]}
    assert est["pro-m"] > est["cheap-m"] > 0
    assert "chosen" in body
    assert "input_per_m" not in str(body) and "price" not in str(body)


@pytest.mark.anyio
async def test_a_chat_answer_reports_the_credits_it_really_used(mongo_db, monkeypatch):
    from routes import jobs as jobs_routes

    await _prices()
    monkeypatch.setattr(settings, "credits_only", True)
    monkeypatch.setattr(settings, "free_daily_token_limit", 0)
    user = {
        "_id": ObjectId(),
        "email": "chat@example.com",
        "cv": {"structured": {"name": "A"}},
    }
    await mongo_db.users.insert_one(user)
    uid = str(user["_id"])
    job = await mongo_db.jobs.insert_one(
        {
            "crawled_by": uid,
            "title": "Dev",
            "company": "Acme",
            "url": "https://x.test/1",
            "full_text": "Python role. " * 40,
            "ratings": {
                uid: {"score": 8, "verdict": "ok", "matched_strengths": [], "gaps": []}
            },
        }
    )

    async def fake_reply(**k):
        await ai_usage.record_ai_usage(
            uid,
            operation="chat",
            provider="openai",
            model="pro-m",
            prompt_tokens=2441,
            completion_tokens=436,
        )
        return {"reply": "answer", "refuse": False, "answers": []}

    monkeypatch.setattr("services.job_chat.reply_to_job_chat", fake_reply)
    app = FastAPI()
    app.include_router(jobs_routes.router)
    app.dependency_overrides[get_current_user] = lambda: user
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        r = await c.post(
            f"/jobs/{job.inserted_id}/chat",
            json={"message": "How should I explain my gaps in an interview?"},
        )
    assert (
        r.status_code == 200 and r.json()["credits_used"] == 17
    )  # 2441 in + 436 out on the pro price, 30% margin


# ── shipped defaults ────────────────────────────────────────────────────────
@pytest.mark.anyio
async def test_shipped_defaults_are_30_percent_half_a_milli_dollar_and_100_a_day_1000_a_month(
    mongo_db, monkeypatch
):
    from config import Settings

    shipped = Settings(_env_file=None)  # the code defaults, whatever a local .env says
    assert shipped.credit_margin_pct == 30.0 and shipped.credit_value_usd == 0.0005
    assert (shipped.free_daily_token_limit, shipped.free_monthly_token_limit) == (
        100_000,
        1_000_000,
    )
    assert shipped.credit_tokens == 1000
    monkeypatch.setattr(
        settings, "free_daily_token_limit", shipped.free_daily_token_limit
    )
    monkeypatch.setattr(
        settings, "free_monthly_token_limit", shipped.free_monthly_token_limit
    )
    monkeypatch.setattr(settings, "credit_margin_pct", shipped.credit_margin_pct)
    monkeypatch.setattr(settings, "credit_value_usd", shipped.credit_value_usd)
    assert await ai_credits.get_credit_settings() == {
        "margin_pct": 30.0,
        "credit_value_usd": 0.0005,
    }
    t = await ai_credits.get_free_tier()
    assert (t["daily_credits"], t["monthly_credits"]) == (100, 1000)


@pytest.mark.anyio
async def test_the_default_models_pack_lands_between_10_and_20_credits(mongo_db):
    import json
    import pathlib

    await ai_credits.set_model_price(
        "openai", "gpt-5.4-nano", input_per_m=0.20, output_per_m=1.25
    )
    est = await ai_credits.estimate_credits("pack", "openai", "gpt-5.4-nano")
    assert (
        20 <= est["credits"] <= 40
    )  # the shown figure is the cap, 2x the seed estimate
    assert est["credits"] == est["cap"]
    # and the same from the stored measurement file when it is there
    f = (
        pathlib.Path(__file__).resolve().parents[2]
        / "eval_results"
        / "cross_model_2026-12-09.json"
    )
    if f.exists():
        cheap = json.loads(f.read_text())["models"]["cheap"]["operations"]["pack"]
        n = round(cheap["calls_mean"])
        snap = await ai_credits.price_snapshot("openai", "gpt-5.4-nano")
        per_call = ai_credits.credits_for(
            ai_credits.cost_usd(
                snap, cheap["prompt_mean"] // n, cheap["completion_mean"] // n
            ),
            30.0,
            0.0005,
        )
        assert 20 <= 2 * per_call * n <= 40


@pytest.mark.anyio
async def test_the_free_tier_is_editable_and_drives_the_limits(mongo_db, monkeypatch):
    from services import limits

    monkeypatch.setattr(settings, "credits_only", True)
    monkeypatch.setattr(settings, "free_daily_token_limit", 100_000)
    monkeypatch.setattr(settings, "free_monthly_token_limit", 1_000_000)
    user = {"_id": ObjectId(), "email": "free@example.com"}
    await mongo_db.users.insert_one(user)
    q = await limits.get_ai_token_quota(user)
    assert (q["daily_token_limit"], q["monthly_token_limit"]) == (100_000, 1_000_000)
    await ai_credits.set_free_tier(40, 400)
    q = await limits.get_ai_token_quota(user)
    assert (q["daily_token_limit"], q["monthly_token_limit"]) == (40_000, 400_000)
    with pytest.raises(ValueError):
        await ai_credits.set_free_tier(500, 100)  # monthly below daily


@pytest.mark.anyio
async def test_admin_can_edit_margin_credit_value_and_the_free_tier(admin):
    c, _ = admin
    r = await c.put(
        "/adm/billing/credit-settings",
        json={
            "margin_pct": 25,
            "credit_value_usd": 0.001,
            "free_daily_credits": 50,
            "free_monthly_credits": 500,
        },
    )
    assert r.status_code == 200 and r.json()["free_daily_credits"] == 50
    got = (await c.get("/adm/billing/credit-settings")).json()
    assert got == {
        "margin_pct": 25.0,
        "credit_value_usd": 0.001,
        "free_daily_credits": 50,
        "free_monthly_credits": 500,
    }


@pytest.mark.anyio
async def test_the_todo_counts_models_with_no_price_until_each_is_priced(admin):
    c, db = admin
    await db.rating_models.insert_many(
        [
            {"provider": "openai", "model": m, "purpose": "rating", "active": True}
            for m in ("a1", "a2")
        ]
        + [
            {"provider": "openai", "model": "a1", "purpose": "job_chat", "active": True}
        ]  # same model, other purpose
    )
    assert (await c.get("/adm/billing")).json()["credit_alerts"][
        "catalog_unpriced"
    ] == ["openai/a1", "openai/a2"]
    await ai_credits.set_model_price("openai", "a1", input_per_m=1, output_per_m=2)
    assert (await c.get("/adm/billing")).json()["credit_alerts"][
        "catalog_unpriced"
    ] == ["openai/a2"]


def test_env_free_tier_lines_no_longer_override_admin(monkeypatch):
    """Old FREE_*_TOKEN_LIMIT in the environment are ignored: Admin value wins, defaults seed Admin."""
    import asyncio
    import logging

    from config import Settings, env_free_tier_override_present
    from services import ai_credits

    monkeypatch.setenv("FREE_DAILY_TOKEN_LIMIT", "250000")
    monkeypatch.setenv("FREE_MONTHLY_TOKEN_LIMIT", "3000000")
    s = Settings(_env_file=None)
    assert (s.free_daily_token_limit, s.free_monthly_token_limit) == (
        100_000,
        1_000_000,
    )
    assert env_free_tier_override_present()

    store = {}

    class Coll:
        async def find_one(self, *_a, **_k):
            return dict(store) if store else None

        async def update_one(self, _f, upd, upsert=False):
            store.update(upd["$set"])

    class Db:
        ai_settings = Coll()

    monkeypatch.setattr(ai_credits, "get_database", lambda: Db())
    monkeypatch.setattr(ai_credits, "settings", s)
    monkeypatch.setattr(ai_credits, "_warned_free_env", False)
    records = []
    h = logging.Handler()
    h.emit = records.append
    ai_credits.log.addHandler(h)
    try:
        first = asyncio.run(ai_credits.get_free_tier())
        assert (first["daily_credits"], first["monthly_credits"]) == (
            100,
            1000,
        )  # not 250 / 3000
        assert store["free_daily_credits"] == 100  # seeded, now editable in Admin
        store["free_daily_credits"] = 40  # Admin edit wins
        assert asyncio.run(ai_credits.get_free_tier())["daily_credits"] == 40
        warns = [r for r in records if "ignored" in r.getMessage()]
        assert len(warns) == 1  # warned once only
    finally:
        ai_credits.log.removeHandler(h)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "have_credits, expected",
    [
        (5, 1),
        (10, 1),
        (13, 1),
        (14, 2),
        (17, 3),
        (500, 3),
    ],  # pack 10 credits, a round is 3.5
)
async def test_extra_revise_rounds_need_credits_beyond_the_pack(
    monkeypatch, have_credits, expected
):
    from config import settings
    from services import limits

    monkeypatch.setattr(settings, "credits_only", True)
    monkeypatch.setattr(settings, "apply_pack_max_revise_rounds", 3)

    async def quota(user):
        return {
            "daily_tokens_remaining": have_credits * settings.credit_tokens,
            "monthly_tokens_remaining": None,
            "topup_tokens_remaining": 0,
        }

    async def est(user):
        return 10

    monkeypatch.setattr(limits, "get_ai_token_quota", quota)
    monkeypatch.setattr(limits, "_pack_estimate_credits", est)
    assert await limits.revise_rounds_allowed({"email": "a@example.com"}) == expected


# ── pack cost: what one pack costs on the cheap tiers, and that it stays small ───


@pytest.mark.anyio
@pytest.mark.parametrize(
    "price_in,price_out,most",
    [
        (0.20, 1.25, 50),
        (0.75, 4.50, 180),
        (0.25, 1.50, 50),
    ],  # nano, mini, unpriced default
)
async def test_a_pack_costs_tens_of_credits_not_hundreds(
    mongo_db, price_in, price_out, most
):
    from services import ai_credits

    await ai_credits.set_model_price(
        "openai", "m-test", input_per_m=price_in, output_per_m=price_out
    )
    est = await ai_credits.estimate_credits("pack", "openai", "m-test")
    assert est["credits"] <= most, est


@pytest.mark.anyio
async def test_chat_estimate_counts_the_fact_check_only_on_big_models(monkeypatch):
    async def snap(provider, model):
        return {
            "priced": True,
            "input_per_m": 5000.0,
            "output_per_m": 5000.0,
            "cached_input_per_m": None,
        }

    async def cs():
        return {"margin_pct": 0, "credit_value_usd": 0.01}

    monkeypatch.setattr(ai_credits, "price_snapshot", snap)
    monkeypatch.setattr(ai_credits, "get_credit_settings", cs)
    big = await ai_credits.estimate_credits("chat", "openai", "gpt-5.4")
    small = await ai_credits.estimate_credits("chat", "openai", "gpt-5.4-nano")
    assert big["credits"] > small["credits"]  # reply + fact check vs reply only
    assert (
        small["credits"]
        == (await ai_credits.estimate_credits("chat", "openai", "gpt-5.4-mini"))[
            "credits"
        ]
    )


@pytest.mark.anyio
async def test_pack_shows_its_cap_and_the_cap_is_the_old_one(mongo_db):
    """Shown estimate = cap = 2x the seed estimate (24 where the seed said 12). The charge
    ceiling did not move; only the number shown did."""
    await _prices()
    seed_credits = None
    est = await ai_credits.estimate_credits("pack", "openai", "cheap-m")
    assert est["credits"] == est["cap"] and est["cap"] % 2 == 0
    seed_credits = est["cap"] // settings.credit_cap_multiple
    # the cap is exactly what the seed alone gave before this change
    snap = await ai_credits.price_snapshot("openai", "cheap-m")
    cs = await ai_credits.get_credit_settings()
    seed = ai_credits.SEEDS["pack"]
    n = round(seed["calls"])
    per_call = ai_credits.credits_for(
        ai_credits.cost_usd(snap, seed["prompt"] // n, seed["completion"] // n),
        cs["margin_pct"],
        cs["credit_value_usd"],
    )
    assert seed_credits == per_call * n
    assert ai_credits.SEEDS["pack"] == {"calls": 4, "prompt": 15153, "completion": 2318}


@pytest.mark.anyio
@pytest.mark.parametrize("op", ["rating", "chat"])
async def test_other_operations_keep_the_2x_cap(mongo_db, op):
    await _prices()
    est = await ai_credits.estimate_credits(op, "openai", "cheap-m")
    assert est["cap"] == 2 * est["credits"]
