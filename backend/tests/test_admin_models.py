"""Admin model settings: default + same-provider backup per job type, provider on/off,
catalog edit, Test button, .env as emergency fallback only, no key ever returned."""

import logging

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from config import settings
from deps import get_current_user
from routes import admin as admin_routes
from services import ai_models
from services.ai_models import resolve_model_chain, default_source
from services import model_health
from tests.test_model_pick import FakeLLM, _add

SECRET = "sk-SECRET-VALUE-1234567890"


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "mistral")
    monkeypatch.setattr(settings, "rating_provider", "mistral")
    monkeypatch.setattr(settings, "rating_model", "mistral-env-model")
    monkeypatch.setattr(settings, "mistral_api_key", SECRET)
    monkeypatch.setattr(settings, "openai_api_key", "sk-openai-SECRET-xyz")
    monkeypatch.setattr(settings, "deepseek_api_key", "")
    monkeypatch.setattr(ai_models, "_env_logged", set())
    monkeypatch.setattr(
        "services.llm._make_llm",
        lambda provider, model, **kw: FakeLLM(provider, model, {"gone"}, []),
    )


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
    async with _client("admin@example.com") as c:
        yield c, mongo_db


async def _row(db, provider, model, purpose, **kw):
    await _add(db, provider, model, purpose, default=kw.get("default", False))
    doc = await db.rating_models.find_one(
        {"provider": provider, "model": model, "purpose": purpose}
    )
    return str(doc["_id"])


# ── .env is an emergency fallback only ─────────────────────────────────────
@pytest.mark.anyio
async def test_empty_catalog_falls_back_to_env_logs_a_warning_and_raises_the_red_item(
    mongo_db, caplog
):
    with caplog.at_level(logging.WARNING, logger="services.ai_models"):
        chain = await resolve_model_chain({}, "rating")
    assert chain == [("mistral", "mistral-env-model")]
    assert any("no admin default for rating" in r.message for r in caplog.records)
    assert await default_source("rating") == "env"

    async def probe(p, m):
        return {"ok": True, "error": ""}

    health = await model_health.check_default_models(probe=probe)
    assert {r["purpose"] for r in health["results"] if r["source"] == "env"} == {
        "rating",
        "job_chat",
        "apply_pack",
        "cv_parsing",
    }


@pytest.mark.anyio
async def test_catalog_default_beats_env_and_the_unused_env_names_are_logged_once(
    mongo_db, caplog
):
    await _add(mongo_db, "openai", "gpt-cat", "rating", default=True)
    with caplog.at_level(logging.INFO, logger="services.ai_models"):
        assert await resolve_model_chain({}, "rating") == [("openai", "gpt-cat")]
        await resolve_model_chain({}, "rating")
    unused = [r for r in caplog.records if "are unused" in r.message]
    assert len(unused) == 1 and "RATING_MODEL" in unused[0].getMessage()
    assert await default_source("rating") == "catalog"


@pytest.mark.anyio
async def test_backup_follows_the_default_and_job_chat_has_its_own_row(mongo_db):
    await _add(mongo_db, "openai", "gpt-main", "job_chat", default=True)
    await mongo_db.rating_models.insert_one(
        {
            "provider": "openai",
            "model": "gpt-bak",
            "purpose": "job_chat",
            "active": True,
            "is_backup": True,
        }
    )
    await _add(mongo_db, "mistral", "other", "apply_pack", default=True)
    assert await resolve_model_chain({}, "job_chat") == [
        ("openai", "gpt-main"),
        ("openai", "gpt-bak"),
    ]
    assert await resolve_model_chain({}, "apply_pack") == [("mistral", "other")]


@pytest.mark.anyio
async def test_job_chat_without_its_own_default_uses_the_apply_pack_default_as_before(
    mongo_db,
):
    await _add(mongo_db, "openai", "gpt-pack", "apply_pack", default=True)
    assert await resolve_model_chain({}, "job_chat") == [("openai", "gpt-pack")]


# ── provider on/off ─────────────────────────────────────────────────────────
@pytest.mark.anyio
async def test_provider_without_a_key_shows_no_key_and_cannot_be_enabled(admin):
    c, _ = admin
    rows = {
        p["provider"]: p for p in (await c.get("/adm/ai-providers")).json()["providers"]
    }
    assert rows["deepseek"]["has_key"] is False and rows["deepseek"]["enabled"] is False
    assert rows["openai"]["has_key"] and rows["openai"]["enabled"]
    r = await c.patch("/adm/ai-providers/deepseek", json={"enabled": True})
    assert r.status_code == 422 and "no key" in r.json()["detail"].lower()


@pytest.mark.anyio
async def test_a_switched_off_provider_is_skipped_everywhere(admin):
    c, db = admin
    await _add(db, "openai", "gpt-a", "rating", default=True)
    assert (await c.patch("/adm/ai-providers/openai", json={"enabled": False})).json()[
        "enabled"
    ] is False
    assert await ai_models.list_models("rating", active_only=True) == []
    # default is unusable, so env (mistral) is the emergency fallback and the red item shows.
    # Someone who picked OpenAI is asked first: nothing goes to another company (A7).
    assert await resolve_model_chain({}, "rating") == [("mistral", "mistral-env-model")]
    assert (
        await resolve_model_chain(
            {"rating_provider": "openai", "rating_model": "gpt-a"}, "rating"
        )
        == []
    )
    assert await default_source("rating") == "env"
    await c.patch("/adm/ai-providers/openai", json={"enabled": True})
    assert await resolve_model_chain({}, "rating") == [("openai", "gpt-a")]


@pytest.mark.anyio
async def test_every_provider_off_leaves_no_chain_and_a_clean_error(admin):
    c, _ = admin
    for p in ("mistral", "openai"):
        await c.patch(f"/adm/ai-providers/{p}", json={"enabled": False})
    assert await resolve_model_chain({}, "rating") == []
    with pytest.raises(ai_models.ModelUnavailableError):
        await ai_models.pick_llm({}, "rating", lambda **k: None)


# ── default + backup rules, edit ────────────────────────────────────────────
@pytest.mark.anyio
async def test_backup_must_share_the_defaults_provider(admin):
    from tests.conftest import flat_price

    c, db = admin
    await flat_price("openai", "gpt-b")  # priced, so only the provider rule can refuse
    await flat_price("mistral", "m-b")
    d = await _row(db, "openai", "gpt-d", "rating", default=True)
    same = await _row(db, "openai", "gpt-b", "rating")
    other = await _row(db, "mistral", "m-b", "rating")
    assert (
        await c.patch(f"/adm/ai-models/{other}", json={"is_backup": True})
    ).status_code == 422
    ok = await c.patch(f"/adm/ai-models/{same}", json={"is_backup": True})
    assert ok.status_code == 200 and ok.json()["is_backup"] is True
    assert (
        await c.patch(f"/adm/ai-models/{d}", json={"is_backup": True})
    ).status_code == 422
    # moving the default to another provider drops the now-mismatched backup
    from services import ai_credits

    await ai_credits.set_model_price(
        "mistral", "m-b", input_per_m=1.0, output_per_m=2.0
    )
    await c.patch(f"/adm/ai-models/{other}", json={"is_default": True})
    assert (await db.rating_models.find_one({"model": "gpt-b"}))["is_backup"] is False


@pytest.mark.anyio
async def test_a_provider_with_no_key_cannot_be_the_default(admin):
    c, db = admin
    from services import ai_credits

    await ai_credits.set_model_price(
        "deepseek", "ds-1", input_per_m=1.0, output_per_m=2.0
    )  # priced, so only the key blocks it
    row = await _row(db, "deepseek", "ds-1", "rating")
    r = await c.patch(f"/adm/ai-models/{row}", json={"is_default": True})
    assert r.status_code == 422


@pytest.mark.anyio
async def test_edit_label_provider_and_model_name_with_a_test_for_a_new_name(admin):
    from tests.conftest import flat_price

    c, db = admin
    await flat_price("openai", "gpt-b")
    await flat_price("openai", "gone")  # priced, so the model test is what refuses it
    row = await _row(db, "openai", "gpt-a", "rating")
    assert (await c.patch(f"/adm/ai-models/{row}", json={"label": "Nice name"})).json()[
        "label"
    ] == "Nice name"
    ok = await c.patch(f"/adm/ai-models/{row}", json={"model": "gpt-b"})
    assert ok.status_code == 200 and ok.json()["model"] == "gpt-b"
    bad = await c.patch(f"/adm/ai-models/{row}", json={"model": "gone"})
    assert (
        bad.status_code == 422
        and (await db.rating_models.find_one({"_id": ObjectId(row)}))["model"]
        == "gpt-b"
    )


@pytest.mark.anyio
async def test_the_test_button_rejects_an_invalid_model_and_names_the_status(admin):
    c, _ = admin
    bad = (
        await c.post(
            "/adm/ai-models/test", json={"provider": "mistral", "model": "gone"}
        )
    ).json()
    assert bad["ok"] is False and bad["status"] == "invalid_model"


@pytest.mark.anyio
async def test_the_test_button_names_a_rate_limit(admin, monkeypatch):
    c, _ = admin

    def make(provider, model, **kw):
        class L:
            async def ainvoke(self, m):
                raise RuntimeError("Error code: 429 - rate limit")

        return L()

    monkeypatch.setattr("services.llm._make_llm", make)
    out = (
        await c.post("/adm/ai-models/test", json={"provider": "mistral", "model": "x"})
    ).json()
    assert out["status"] == "rate_limited"


# ── secrets and access ──────────────────────────────────────────────────────
@pytest.mark.anyio
async def test_no_admin_model_route_ever_returns_an_api_key(admin):
    c, db = admin
    await _add(db, "openai", "gpt-a", "rating", default=True)
    await c.patch("/adm/ai-providers/openai", json={"enabled": False})
    bodies = [
        (await c.get("/adm/ai-providers")).text,
        (await c.get("/adm/ai-models", params={"purpose": "rating"})).text,
        (await c.get("/adm/model-health", params={"refresh": True})).text,
        (
            await c.post(
                "/adm/ai-models/test", json={"provider": "mistral", "model": "x"}
            )
        ).text,
        (await c.patch("/adm/ai-providers/openai", json={"enabled": True})).text,
    ]
    for b in bodies:
        assert "SECRET" not in b and SECRET not in b and "api_key" not in b.lower()


@pytest.mark.anyio
@pytest.mark.parametrize(
    "method,path,body",
    [
        ("get", "/adm/ai-providers", None),
        ("patch", "/adm/ai-providers/openai", {"enabled": False}),
        ("get", "/adm/ai-models?purpose=job_chat", None),
        ("patch", "/adm/ai-models/" + "a" * 24, {"label": "x"}),
        (
            "post",
            "/adm/ai-models",
            {"provider": "openai", "model": "x", "purpose": "job_chat"},
        ),
        ("post", "/adm/ai-models/test", {"provider": "openai", "model": "x"}),
        ("get", "/adm/model-health", None),
    ],
)
async def test_a_non_admin_can_neither_read_nor_change_any_of_it(
    mongo_db, monkeypatch, method, path, body
):
    monkeypatch.setattr(settings, "admin_email", "admin@example.com")
    async with _client("someone@example.com") as c:
        r = await getattr(c, method)(path, **({"json": body} if body else {}))
    assert r.status_code == 403
    assert await mongo_db.ai_providers.count_documents({}) == 0


# ── provider data note (shown next to the model in the user picker) ────────
@pytest.mark.anyio
async def test_provider_data_note_defaults_edit_clear_and_user_picker(
    admin, monkeypatch
):
    # Whatever the local .env says, this test is about the direct DeepSeek API.
    monkeypatch.setattr(settings, "deepseek_base_url", "https://api.deepseek.com")
    c, db = admin
    monkeypatch.setattr(settings, "deepseek_api_key", "dk-fake")
    rows = {
        p["provider"]: p for p in (await c.get("/adm/ai-providers")).json()["providers"]
    }
    assert (
        "outside the EU" in rows["deepseek"]["note"]
        and "outside the EU" in rows["xai"]["note"]
    )
    assert rows["openai"]["note"] == ""  # no default for the others

    await _add(db, "deepseek", "deepseek-flash", "rating", default=True)
    await _add(db, "openai", "gpt-a", "rating")

    from routes import users as users_routes

    app = FastAPI()
    app.include_router(users_routes.router)
    app.dependency_overrides[get_current_user] = lambda: {
        "_id": ObjectId(),
        "email": "ana@example.com",
    }

    async def picker():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as uc:
            r = await uc.get("/users/ai-models", params={"purpose": "rating"})
            return {m["provider"]: m["data_note"] for m in r.json()["models"]}

    notes = await picker()
    assert "DeepSeek" in notes["deepseek"] and notes["openai"] == ""

    r = await c.put(
        "/adm/ai-providers/deepseek/note", json={"note": "  Hosted   in   the US.  "}
    )
    assert r.status_code == 200 and r.json()["note"] == "Hosted in the US."
    assert (await picker())["deepseek"] == "Hosted in the US."

    assert (
        await c.put("/adm/ai-providers/deepseek/note", json={"note": ""})
    ).status_code == 200
    assert (await picker())[
        "deepseek"
    ] == ""  # cleared stays cleared, default does not come back

    assert (
        await c.put("/adm/ai-providers/deepseek/note", json={"note": "x" * 161})
    ).status_code == 422
    assert (
        await c.put("/adm/ai-providers/nope/note", json={"note": "x"})
    ).status_code == 422


@pytest.mark.anyio
async def test_provider_note_is_admin_only(mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "admin_email", "admin@example.com")
    async with _client("ana@example.com") as c:
        assert (
            await c.put("/adm/ai-providers/xai/note", json={"note": "x"})
        ).status_code == 403


# ── no price, no enabling ─────────────────────────────────────────────────
@pytest.mark.anyio
async def test_adding_an_unpriced_model_is_refused_with_a_clear_message(admin):
    from tests.conftest import flat_price

    c, db = admin
    body = {"provider": "openai", "model": "gpt-new", "purpose": "rating"}
    r = await c.post("/adm/ai-models", json=body)
    assert r.status_code == 422
    assert "openai/gpt-new has no price yet" in r.json()["detail"]
    assert await db.rating_models.count_documents({"model": "gpt-new"}) == 0

    await flat_price("openai", "gpt-new")
    assert (await c.post("/adm/ai-models", json=body)).status_code == 200


@pytest.mark.anyio
@pytest.mark.parametrize("field", ["active", "is_default", "is_backup"])
async def test_enabling_a_model_in_any_way_needs_a_price(admin, field):
    from tests.conftest import flat_price

    c, db = admin
    await _row(db, "openai", "gpt-keep", "rating", default=True)
    await flat_price("openai", "gpt-keep")
    cid = await _row(db, "openai", "gpt-free", "rating")
    await db.rating_models.update_one(
        {"_id": ObjectId(cid)}, {"$set": {"active": False}}
    )

    r = await c.patch(f"/adm/ai-models/{cid}", json={field: True})
    assert r.status_code == 422 and "no price yet" in r.json()["detail"]
    row = await db.rating_models.find_one({"_id": ObjectId(cid)})
    assert (
        row["active"] is False
        and not row.get("is_default")
        and not row.get("is_backup")
    )

    await flat_price("openai", "gpt-free")
    body = {field: True}
    if field == "is_default":  # a switched-off model cannot become the default
        body["active"] = True
    assert (await c.patch(f"/adm/ai-models/{cid}", json=body)).status_code == 200


@pytest.mark.anyio
async def test_switching_an_unpriced_model_off_is_always_allowed(admin):
    c, db = admin
    cid = await _row(db, "openai", "gpt-old", "rating")
    r = await c.patch(f"/adm/ai-models/{cid}", json={"active": False})
    assert r.status_code == 200 and r.json()["active"] is False


@pytest.mark.anyio
async def test_renaming_a_live_model_to_an_unpriced_one_is_refused(admin):
    from tests.conftest import flat_price

    c, db = admin
    await flat_price("openai", "gpt-a")
    cid = await _row(db, "openai", "gpt-a", "rating")
    r = await c.patch(f"/adm/ai-models/{cid}", json={"model": "gpt-b"})
    assert (
        r.status_code == 422 and "openai/gpt-b has no price yet" in r.json()["detail"]
    )
    assert (await db.rating_models.find_one({"_id": ObjectId(cid)}))["model"] == "gpt-a"


# ── AUDIT A5, A6: a missing default model ───────────────────────────────────
@pytest.mark.anyio
async def test_the_default_model_cannot_be_switched_off_or_removed(admin):
    c, db = admin
    await _add(db, "openai", "gpt-a", "rating", default=True)
    row = await db.rating_models.find_one({"model": "gpt-a"})
    off = await c.patch(f"/adm/ai-models/{row['_id']}", json={"active": False})
    gone = await c.delete(f"/adm/ai-models/{row['_id']}")
    for r in (off, gone):
        assert r.status_code == 422 and "another default" in r.json()["detail"]
    assert await resolve_model_chain({}, "rating") == [("openai", "gpt-a")]


@pytest.mark.anyio
async def test_model_health_shows_a_lost_default_without_a_refresh(admin, monkeypatch):
    from services import model_health as mh

    c, db = admin
    await _add(db, "openai", "gpt-a", "rating", default=True)
    stored = {"purpose": "rating", "source": "catalog", "ok": True}
    monkeypatch.setattr(mh, "HEALTH", {"checked_at": "then", "results": [stored]})
    await c.patch("/adm/ai-providers/openai", json={"enabled": False})
    body = (await c.get("/adm/model-health")).json()
    assert body["results"][0]["source"] == "env"


# ── AUDIT A7: a user's own model is never swapped for another company's ─────
@pytest.mark.anyio
async def test_a_lost_pick_stays_with_the_same_company_or_asks(admin):
    from routes.users import get_available_ai_models

    _, db = admin
    mine = {"_id": "u", "rating_provider": "openai", "rating_model": "gpt-gone"}
    await _add(db, "mistral", "m-a", "rating", default=True)
    # no other OpenAI model: ask, do not send the CV to Mistral
    assert await resolve_model_chain(mine, "rating") == []
    with pytest.raises(ai_models.ModelUnavailableError) as e:
        await ai_models.pick_llm(mine, "rating", lambda **k: None)
    assert "Pick another" in str(e.value)
    body = await get_available_ai_models("rating", user=mine)
    assert body["replaced"] == {"now": ""}
    # another OpenAI model exists: use it and say so
    await _add(db, "openai", "gpt-b", "rating")
    assert await resolve_model_chain(mine, "rating") == [("openai", "gpt-b")]
    body = await get_available_ai_models("rating", user=mine)
    assert body["replaced"] == {"now": "gpt-b"}
    # the admin's assignment is not the user's own choice: falls back as before
    assigned = {**mine, "rating_model_assigned": True, "rating_model": "gpt-gone"}
    await db.deleted_models.insert_one(
        {"provider": "openai", "model": "gpt-gone", "purpose": "rating"}
    )
    await db.rating_models.delete_many({"model": "gpt-b"})
    assert await resolve_model_chain(assigned, "rating") == [("mistral", "m-a")]
    assert (await get_available_ai_models("rating", user=assigned))["replaced"] is None
