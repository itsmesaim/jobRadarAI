"""End-to-end check of per-user model selection. Only the provider factory and
embeddings are faked, so catalog, resolution, fallback and billing code are real."""

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI
from langchain_core.messages import AIMessage

from config import settings
from deps import get_current_user
from routes import admin as admin_routes
from routes import users as user_routes
from services import ai_credits, ai_models, apply_pack, cv_parser, jd_extract
from services import calibration, job_chat, llm as llm_mod, rating, text_cleanup
from tests.conftest import FakeEmbeddings

PRO, STD, BACKUP = "pro-secret", "std-default", "std-backup"
PURPOSES = ("rating", "job_chat", "apply_pack", "cv_parsing")
RUNNERS = ("rating", "job_chat", "apply_pack", "cv_parsing")
JD = "We need a Python FastAPI backend developer with MongoDB and Docker. " * 20
CV = {
    "structured": {
        "name": "Riley",
        "summary": "Python developer",
        "skills": ["Python", "FastAPI"],
        "experience": [],
    },
    "raw_text": "Riley Python FastAPI developer",
}
CALLS: list = []  # model name of every provider call
BAD: set = set()  # models the fake provider rejects


class Fake:
    def __init__(self, provider, model, schema=None):
        self.provider, self.model, self.schema = provider, model, schema

    def with_structured_output(self, schema, **kw):
        return Fake(self.provider, self.model, schema)

    def bind(self, **kw):
        return self

    def model_copy(self, **kw):
        return self

    async def ainvoke(self, messages, **kw):
        CALLS.append(self.model)
        if self.model in BAD:
            raise ValueError(f"Error code: 400 - Invalid model: {self.model}")
        usage = {"prompt_tokens": 1000, "completion_tokens": 500, "total_tokens": 1500}
        raw = AIMessage(content="{}", response_metadata={"token_usage": usage})
        if self.schema is None:
            return raw
        parsed = None
        if self.schema.__name__ == "JobRating":
            parsed = self.schema(
                score=8,
                matched_strengths=["Python"],
                gaps=[],
                verdict="Python FastAPI backend fit.",
                auto_reject=False,
            )
        elif self.schema.__name__ == "ChatReply":
            parsed = self.schema(reply="Good fit.", answers=[])
        return {"parsed": parsed, "raw": raw}


@pytest.fixture(autouse=True)
def world(monkeypatch):
    CALLS.clear()
    BAD.clear()
    for k in ("openai", "mistral", "anthropic", "xai", "deepseek"):
        monkeypatch.setattr(settings, f"{k}_api_key", "fake-key")
    monkeypatch.setattr(settings, "llm_provider", "openai")
    monkeypatch.setattr(settings, "rating_provider", "openai")
    monkeypatch.setattr(settings, "rating_model", "env-rating")
    monkeypatch.setattr(settings, "openai_model", "env-openai")
    monkeypatch.setattr(settings, "admin_email", "admin@example.com")

    def make(provider, model, **kw):
        return Fake(provider, model or ai_models.env_model(provider))

    monkeypatch.setattr(llm_mod, "_make_llm", make)
    emb = FakeEmbeddings()

    async def none(*a, **k):
        return None

    monkeypatch.setattr(llm_mod, "get_embeddings", lambda: emb)
    monkeypatch.setattr(rating, "get_embeddings", lambda: emb)
    monkeypatch.setattr(rating, "_get_jd_embedding", none)
    llm_mod.get_llm.cache_clear()
    llm_mod.get_rating_llm.cache_clear()
    yield
    llm_mod.get_llm.cache_clear()
    llm_mod.get_rating_llm.cache_clear()


@pytest.fixture
async def db(mongo_db):
    for purpose in PURPOSES:
        for model, extra in (
            (STD, {"is_default": True}),
            (BACKUP, {"is_backup": True}),
            (PRO, {"active": False}),
        ):
            await mongo_db.rating_models.insert_one(
                {
                    "provider": "openai",
                    "model": model,
                    "purpose": purpose,
                    "active": True,
                    "is_default": False,
                    **extra,
                }
            )
    for model, price in ((STD, 1.0), (BACKUP, 2.0), (PRO, 50.0)):
        await ai_credits.set_model_price(
            "openai", model, input_per_m=price, output_per_m=price
        )
    return mongo_db


async def new_user(db, email="bob@example.com", **fields):
    doc = {"_id": ObjectId(), "email": email, "name": "Riley", "cv": CV, **fields}
    await db.users.insert_one(doc)
    return doc


def client(as_user):
    app = FastAPI()
    app.include_router(admin_routes.router, prefix="/adm")
    app.include_router(user_routes.router)  # router carries its own /users prefix
    app.dependency_overrides[get_current_user] = lambda: as_user
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    )


ADMIN = {"_id": ObjectId(), "email": "admin@example.com"}


async def run(purpose, user, message="why is my score 7?"):
    """Call the real feature entry point. Returns the models actually called."""
    CALLS.clear()
    job = {"_id": ObjectId(), "title": "Dev", "company": "Acme", "full_text": JD}
    try:
        if purpose == "rating":
            await rating.rate_job_for_user(job, user)
        elif purpose == "job_chat":
            await job_chat.reply_to_job_chat(
                job=job, user=user, rating={"score": 7}, message=message
            )
        elif purpose == "cv_parsing":
            await cv_parser.parse_cv_with_llm("Riley Python developer", user)
        else:
            async for _ in apply_pack.generate_apply_pack_stream(
                job, user, {"score": 8, "gaps": []}
            ):
                pass
    except Exception as e:  # fake output is minimal; the call and its bill come first
        print(f"{purpose} stopped after call: {type(e).__name__}: {e}")
    assert CALLS, f"{purpose}: no provider call was made"
    return set(CALLS)


async def assign(db, user, model=PRO):
    async with client(ADMIN) as c:
        for purpose in ("rating", "apply_pack", "cv_parsing"):
            r = await c.patch(
                f"/adm/users/{user['_id']}/model",
                json={"provider": "openai", "model": model, "purpose": purpose},
            )
            assert r.status_code == 200, r.text
    return await db.users.find_one({"_id": user["_id"]})


async def set_strong(model):
    async with client(ADMIN) as c:
        r = await c.put(
            "/adm/chat-routing", json={"enabled": True, "strong": {"openai": model}}
        )
        assert r.status_code == 200, r.text


# ── 1. the admin-assigned model is used ────────────────────────────────────


async def switch_on(db):
    """A switched-off model is never used, even assigned (tests/test_model_blocked.py)."""
    await db.rating_models.update_many({"model": PRO}, {"$set": {"active": True}})


@pytest.mark.anyio
@pytest.mark.parametrize("purpose", RUNNERS)
async def test_c1_assigned_model_used(db, purpose):
    await switch_on(db)
    user = await assign(db, await new_user(db))
    assert await run(purpose, user) == {PRO}


@pytest.mark.anyio
async def test_c1_assigned_model_kept_on_hard_chat_question(db):
    await switch_on(db)
    user = await assign(db, await new_user(db))
    await set_strong(STD)
    assert await run("job_chat", user, "help me negotiate") == {PRO}


@pytest.mark.anyio
async def test_c1_unchanged_save_keeps_the_assigned_model(db):
    user = await assign(db, await new_user(db))
    async with client(user) as c:
        body = (await c.get("/users/preferences")).json()
        r = await c.patch("/users/preferences", json=body)
    assert r.status_code == 200, r.text
    fresh = await db.users.find_one({"_id": user["_id"]})
    assert fresh["rating_model"] == fresh["cv_parsing_model"] == PRO


# ── 2. nobody else reaches it ──────────────────────────────────────────────


@pytest.mark.anyio
@pytest.mark.parametrize("field", ["rating", "apply_pack", "cv_parsing"])
@pytest.mark.parametrize("provider", ["openai", "OpenAI"])
async def test_c2_direct_api_pick_rejected(db, field, provider):
    user = await new_user(db)
    async with client(user) as c:
        r = await c.patch(
            "/users/preferences",
            json={f"{field}_provider": provider, f"{field}_model": PRO},
        )
    fresh = await db.users.find_one({"_id": user["_id"]})
    assert r.status_code == 400, r.text
    assert fresh.get(f"{field}_model") != PRO


@pytest.mark.anyio
@pytest.mark.parametrize("purpose", ["rating", "apply_pack", "cv_parsing"])
async def test_c2_not_listed_to_users(db, purpose):
    async with client(await new_user(db)) as c:
        r = await c.get("/users/ai-models", params={"purpose": purpose})
    assert r.status_code == 200, r.text
    assert PRO not in [m["model"] for m in r.json()["models"]]


@pytest.mark.anyio
async def test_c2_user_cannot_call_admin_override(db):
    user = await new_user(db)
    async with client(user) as c:
        r = await c.patch(
            f"/adm/users/{user['_id']}/model",
            json={"provider": "openai", "model": PRO, "purpose": "rating"},
        )
    assert r.status_code == 403, r.text


@pytest.mark.anyio
@pytest.mark.parametrize("flag", ["is_default", "is_backup"])
@pytest.mark.parametrize("purpose", PURPOSES)
async def test_c2_inactive_default_or_backup_not_used(db, purpose, flag):
    """Admin flags the inactive model as default/backup: it must not be reached."""
    doc = await db.rating_models.find_one({"purpose": purpose, "model": PRO})
    async with client(ADMIN) as c:
        await c.patch(f"/adm/ai-models/{doc['_id']}", json={flag: True})
    if flag == "is_backup":
        BAD.add(STD)  # force the fallback path
    assert PRO not in await run(purpose, await new_user(db))


@pytest.mark.anyio
@pytest.mark.parametrize("purpose", RUNNERS)
async def test_c2_deactivated_model_dropped_for_users_who_had_picked_it(db, purpose):
    field = "apply_pack" if purpose == "job_chat" else purpose
    user = await new_user(
        db, **{f"{field}_provider": "openai", f"{field}_model": PRO}
    )  # picked while it was active, then switched off
    assert PRO not in await run(purpose, user)


@pytest.mark.anyio
@pytest.mark.parametrize("purpose", RUNNERS)
async def test_c2_env_fallback_skips_inactive_model(db, purpose, monkeypatch):
    """No admin default, and .env names the inactive model."""
    await db.rating_models.update_many({}, {"$set": {"is_default": False}})
    monkeypatch.setattr(settings, "rating_model", PRO)
    monkeypatch.setattr(settings, "openai_model", PRO)
    assert PRO not in await run(purpose, await new_user(db))


@pytest.mark.anyio
async def test_c2_env_side_call_skips_inactive_model(db, monkeypatch):
    """JD extraction calls get_llm() with no pick, so it runs the .env model."""
    monkeypatch.setattr(settings, "openai_model", PRO)
    try:
        await jd_extract.llm_title_company(JD, str(ObjectId()))
    except Exception as e:
        print(e)
    assert CALLS and PRO not in CALLS


@pytest.mark.anyio
async def test_c2_chat_strong_model_skips_inactive(db):
    await set_strong(PRO)
    assert PRO not in await run("job_chat", await new_user(db), "help me negotiate")


# ── 3. no pick gets the admin default ──────────────────────────────────────


@pytest.mark.anyio
@pytest.mark.parametrize("purpose", RUNNERS)
async def test_c3_no_pick_gets_default(db, purpose):
    assert await run(purpose, await new_user(db)) == {STD}


@pytest.mark.anyio
async def test_c3_chat_without_own_default_uses_pack_default(db):
    await db.rating_models.delete_many({"purpose": "job_chat"})
    assert await run("job_chat", await new_user(db)) == {STD}


# ── 4. usage and cost logged against the model that ran ────────────────────

OPS = {
    "rating": "job_rating",
    "job_chat": "job_chat",
    "apply_pack": "apply_pack",
    "cv_parsing": "cv_parse",
}
PRICE = {STD: 1.0, BACKUP: 2.0, PRO: 50.0}


async def assert_billed(db, user, purpose, model):
    rows = await db.ai_usage_log.find(
        {"user_id": str(user["_id"]), "operation": OPS[purpose]}
    ).to_list(None)
    assert rows, "no usage row"
    assert {r["model"] for r in rows} == {model}
    for r in rows:
        assert r["cost_usd"] == pytest.approx(1500 / 1e6 * PRICE[model])


@pytest.mark.anyio
@pytest.mark.parametrize("purpose", RUNNERS)
@pytest.mark.parametrize("pick", ["default", "assigned"])
async def test_c4_billed_model(db, purpose, pick):
    user = await new_user(db)
    if pick == "assigned":
        await switch_on(db)
        user = await assign(db, user)
    await run(purpose, user)
    await assert_billed(db, user, purpose, PRO if pick == "assigned" else STD)


@pytest.mark.anyio
@pytest.mark.parametrize("purpose", RUNNERS)
async def test_c4_billed_model_after_backup_fallback(db, purpose):
    BAD.add(STD)
    user = await new_user(db)
    assert BACKUP in await run(purpose, user)
    await assert_billed(db, user, purpose, BACKUP)


@pytest.mark.anyio
async def test_c4_billed_model_after_chat_escalation(db):
    await set_strong(BACKUP)
    user = await new_user(db)
    assert await run("job_chat", user, "help me negotiate") == {BACKUP}
    await assert_billed(db, user, "job_chat", BACKUP)


@pytest.mark.anyio
@pytest.mark.parametrize("purpose", RUNNERS)
async def test_c3_default_survives_flagging_the_inactive_model(db, purpose):
    doc = await db.rating_models.find_one({"purpose": purpose, "model": PRO})
    async with client(ADMIN) as c:
        await c.patch(f"/adm/ai-models/{doc['_id']}", json={"is_default": True})
    assert await run(purpose, await new_user(db)) == {STD}


# ── calls with no pick: calibration, note tidying, roast ───────────────────


async def side_call(name, db):
    user = await new_user(db)
    CALLS.clear()
    if name == "calibration":
        for i in range(calibration.MIN_FEEDBACK_FOR_CALIBRATION):
            await db.jobs.insert_one(
                {
                    "crawled_by": str(user["_id"]),
                    "title": f"Dev {i}",
                    "company": "Acme",
                    "rating_feedback": {
                        str(user["_id"]): {"stars": 2, "comment": "too senior"}
                    },
                }
            )
        await calibration.regenerate_calibration_notes(str(user["_id"]))
    elif name == "tidy":
        await text_cleanup.clean_candidate_text("i like pyhton", "notes")
    else:
        await rating.roast_job_fit(
            {"_id": ObjectId(), "title": "Dev", "full_text": JD}, user
        )
    return set(CALLS)


SIDE = ("calibration", "tidy", "roast")


@pytest.mark.anyio
@pytest.mark.parametrize("name", SIDE)
async def test_c2_side_call_runs_env_model_normally(db, name):
    assert await side_call(name, db) == {"env-openai"}


@pytest.mark.anyio
@pytest.mark.parametrize("name", SIDE)
async def test_c2_side_call_skips_inactive_env_model(db, name, monkeypatch):
    monkeypatch.setattr(settings, "openai_model", PRO)
    calls = await side_call(name, db)
    assert calls and PRO not in calls


@pytest.mark.anyio
@pytest.mark.parametrize("name", SIDE)
async def test_c2_side_call_makes_no_call_without_a_safe_model(db, name, monkeypatch):
    monkeypatch.setattr(settings, "openai_model", PRO)
    await db.rating_models.delete_many({"active": True})
    assert await side_call(name, db) == set()


# ── extras ─────────────────────────────────────────────────────────────────


@pytest.mark.anyio
async def test_c4_rated_by_model_is_the_backup(db):
    BAD.add(STD)
    job = {"_id": ObjectId(), "title": "Dev", "company": "Acme", "full_text": JD}
    out = await rating.rate_job_for_user(job, await new_user(db))
    assert out["rated_by_model"] == f"openai:{BACKUP}"


@pytest.mark.anyio
async def test_c2_rejected_default_leaves_current_default(db):
    doc = await db.rating_models.find_one({"purpose": "rating", "model": PRO})
    async with client(ADMIN) as c:
        r = await c.patch(f"/adm/ai-models/{doc['_id']}", json={"is_default": True})
    assert r.status_code == 422, r.text
    assert (await ai_models.get_default_model("rating"))["model"] == STD


@pytest.mark.anyio
async def test_c1_user_changing_the_pick_drops_the_assignment(db):
    user = await assign(db, await new_user(db))
    async with client(user) as c:
        r = await c.patch(
            "/users/preferences",
            json={"rating_provider": "openai", "rating_model": STD},
        )
    assert r.status_code == 200, r.text
    fresh = await db.users.find_one({"_id": user["_id"]})
    assert fresh["rating_model_assigned"] is False


@pytest.mark.anyio
async def test_c1_backfill_marks_only_logged_admin_picks(db):
    pick = {"rating_provider": "openai", "rating_model": PRO}
    logged = await new_user(db, "a@example.com", **pick)
    own = await new_user(db, "b@example.com", **pick)
    await db.admin_log.insert_one(
        {"action": "user_model", "detail": f"a@example.com: rating openai/{PRO}"}
    )
    assert await ai_models.backfill_admin_assigned(db) == 1
    assert await ai_models.backfill_admin_assigned(db) == 0
    assert (await db.users.find_one({"_id": logged["_id"]}))["rating_model_assigned"]
    assert "rating_model_assigned" not in await db.users.find_one({"_id": own["_id"]})


@pytest.mark.anyio
@pytest.mark.parametrize("purpose", RUNNERS)
async def test_c2_deleted_model_dropped_for_users_who_had_picked_it(db, purpose):
    field = "apply_pack" if purpose == "job_chat" else purpose
    user = await new_user(db, **{f"{field}_provider": "openai", f"{field}_model": PRO})
    await db.rating_models.delete_many({"model": PRO})
    assert await run(purpose, user) == {STD}
