"""A token from an email link does one job. It never signs anybody in."""

import httpx
import jwt
import pytest
from bson import ObjectId
from fastapi import Depends, FastAPI

from config import settings
from core import security
from deps import get_current_user
from routes import support as support_routes


def _sign(payload):
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def _old_link_token(uid):
    """The shape of every unsubscribe link already sent."""
    return _sign({"sub": uid, "purpose": "unsubscribe"})


@pytest.fixture
async def env(mongo_db):
    uid = ObjectId()
    await mongo_db.users.insert_one(
        {"_id": uid, "email": "u@example.com", "marketing_opt_in": True}
    )
    app = FastAPI()
    app.include_router(support_routes.router)

    @app.get("/me")
    async def me(user=Depends(get_current_user)):
        return {"email": user["email"]}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as c:
        yield c, mongo_db, str(uid)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "make",
    [
        _old_link_token,
        support_routes.unsubscribe_token,
        security.create_password_reset_token,
        security.create_mfa_pending_token,
        lambda uid: _sign({"sub": uid}),
        lambda uid: _sign({"sub": uid, "typ": "access"}),  # no expiry
    ],
    ids=["sent-link", "new-link", "pwd-reset", "mfa", "no-typ", "no-exp"],
)
async def test_only_a_login_token_signs_in(env, make):
    c, _, uid = env
    auth = {"Authorization": f"Bearer {make(uid)}"}
    assert (await c.get("/me", headers=auth)).status_code == 401
    assert (await c.get("/support/marketing", headers=auth)).status_code == 401
    r = await c.put("/support/marketing", headers=auth, json={"opt_in": True})
    assert r.status_code == 401


@pytest.mark.anyio
async def test_a_login_token_still_signs_in(env):
    c, _, uid = env
    auth = {"Authorization": f"Bearer {security.create_access_token(uid)}"}
    assert (await c.get("/me", headers=auth)).status_code == 200


@pytest.mark.anyio
@pytest.mark.parametrize("make", [_old_link_token, support_routes.unsubscribe_token])
async def test_sent_and_new_links_unsubscribe(env, make):
    c, db, uid = env
    r = await c.get("/support/unsubscribe", params={"token": make(uid)})
    assert r.status_code == 200
    assert (await db.users.find_one())["marketing_opt_in"] is False


@pytest.mark.anyio
async def test_a_login_token_is_not_an_unsubscribe_link(env):
    c, _, uid = env
    token = security.create_access_token(uid)
    r = await c.get("/support/unsubscribe", params={"token": token})
    assert r.status_code == 400
