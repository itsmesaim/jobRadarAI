"""A deleted or switched-off model is never used: user pick, admin assignment, .env or chat
routing. Fake provider calls, nothing billed."""

import logging

import pytest

from config import settings
from services import ai_models
from tests.test_model_selection_verify import (  # noqa: F401  (db is a fixture)
    ADMIN,
    CALLS,
    PRO,
    RUNNERS,
    STD,
    assign,
    client,
    db,
    new_user,
    run,
    set_strong,
    world,
)

pytestmark = pytest.mark.anyio
CUSTOM = "gpt-only-for-me"  # assigned by the admin, never in the catalog


def field(purpose):
    return "apply_pack" if purpose == "job_chat" else purpose


async def picked(db, purpose, model, **extra):
    f = field(purpose)
    return await new_user(
        db, **{f"{f}_provider": "openai", f"{f}_model": model, **extra}
    )


async def delete_through_admin(db, model):
    async for row in db.rating_models.find({"model": model}):
        async with client(ADMIN) as c:
            assert (await c.delete(f"/adm/ai-models/{row['_id']}")).status_code == 200


async def add_and_delete(db, model):
    for purpose in ("rating", "apply_pack", "cv_parsing"):
        await ai_models.create_model("openai", model, model, purpose)
    await delete_through_admin(db, model)


@pytest.mark.parametrize("purpose", RUNNERS)
async def test_assigned_switched_off_model_falls_back_and_is_logged(
    db, purpose, caplog
):
    user = await assign(db, await new_user(db))  # PRO is switched off
    with caplog.at_level(logging.WARNING):
        assert await run(purpose, user) == {STD}
    assert PRO in caplog.text


@pytest.mark.parametrize("purpose", RUNNERS)
async def test_assigned_deleted_model_falls_back(db, purpose):
    user = await assign(db, await new_user(db))
    await delete_through_admin(db, PRO)
    assert await run(purpose, user) == {STD}


@pytest.mark.parametrize("purpose", RUNNERS)
async def test_assigned_model_outside_the_catalog_still_runs(db, purpose):
    user = await assign(db, await new_user(db), CUSTOM)
    assert await run(purpose, user) == {CUSTOM}


@pytest.mark.parametrize("purpose", RUNNERS)
async def test_deleted_model_named_in_env_is_not_used(db, purpose, monkeypatch):
    await add_and_delete(db, CUSTOM)
    await db.rating_models.update_many({}, {"$set": {"is_default": False}})
    monkeypatch.setattr(settings, "rating_model", CUSTOM)
    monkeypatch.setattr(settings, "openai_model", CUSTOM)
    assert CUSTOM not in await run(purpose, await new_user(db))


async def test_deleted_model_in_chat_routing_is_not_used(db):
    await add_and_delete(db, CUSTOM)
    await set_strong(CUSTOM)
    used = await run("job_chat", await new_user(db), "help me negotiate")
    assert CUSTOM not in used


async def test_adding_the_model_again_allows_it(db):
    await add_and_delete(db, CUSTOM)
    await ai_models.create_model("openai", CUSTOM, CUSTOM, "rating")
    assert not await ai_models.is_blocked("openai", CUSTOM, "rating")


@pytest.mark.parametrize("purpose", RUNNERS)
async def test_nothing_valid_gives_a_clear_error_and_no_call(db, purpose, monkeypatch):
    user = await picked(db, purpose, PRO)
    await db.rating_models.update_many({}, {"$set": {"active": False}})
    monkeypatch.setattr(settings, "rating_model", PRO)
    monkeypatch.setattr(settings, "openai_model", PRO)
    CALLS.clear()
    assert await ai_models.resolve_model_chain(user, purpose) == []
    with pytest.raises(ai_models.ModelUnavailableError) as error:
        await ai_models.pick_llm(user, purpose, lambda **k: None)
    assert "model" in str(error.value).lower() and not CALLS
