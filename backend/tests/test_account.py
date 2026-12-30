"""Account lifecycle over HTTP: register/exists, change + forgot/reset password,
session invalidation, delete account. Throwaway local Mongo db; no email is sent."""

import httpx
import pytest
from fastapi import FastAPI

from core import rate_limit
from core.security import create_password_reset_token
from routes import auth, users

PW = "TestPass123!"
NEW_PW = "NewPass456!"


@pytest.fixture
async def client(mongo_db, monkeypatch):
    sent = []
    # Never send real mail from tests, even if .env has SMTP configured.
    monkeypatch.setattr(auth, "smtp_configured", lambda: True)
    monkeypatch.setattr(auth, "send_password_reset_email", lambda **kw: sent.append(kw))
    rate_limit._hits.clear()
    await mongo_db.users.create_index("email", unique=True)
    app = FastAPI()
    app.include_router(auth.router)
    app.include_router(users.router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        c.sent_mail = sent
        c.db = mongo_db
        yield c


async def _register(c, email="tester@example.com"):
    r = await c.post(
        "/auth/register", json={"name": "Riley", "email": email, "password": PW}
    )
    assert r.status_code == 201
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _login(c, password, email="tester@example.com"):
    return await c.post("/auth/login", json={"email": email, "password": password})


# ── register ────────────────────────────────────────────────────────────────


@pytest.mark.anyio
async def test_existing_account_any_case_is_409(client):
    await _register(client)
    r = await client.post(
        "/auth/register",
        json={"name": "Riley", "email": "TESTER@Example.com", "password": PW},
    )
    assert r.status_code == 409
    assert "Forgot password" in r.json()["detail"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "body",
    [
        {"name": "R", "email": "a@example.com", "password": PW},  # name too short
        {"name": "Riley", "email": "not-an-email", "password": PW},
        {"name": "Riley", "email": "a@example.com", "password": "short"},
    ],
)
async def test_register_validation_422(client, body):
    assert (await client.post("/auth/register", json=body)).status_code == 422


@pytest.mark.anyio
async def test_register_rate_limit_5_per_minute(client):
    codes = [
        (
            await client.post(
                "/auth/register",
                json={"name": "Riley", "email": f"u{i}@example.com", "password": PW},
            )
        ).status_code
        for i in range(6)
    ]
    assert codes == [201] * 5 + [429]


# ── change password ─────────────────────────────────────────────────────────


@pytest.mark.anyio
async def test_change_password_flow(client):
    h = await _register(client)
    bad = await client.post(
        "/auth/change-password",
        headers=h,
        json={"current_password": "wrong", "new_password": NEW_PW},
    )
    assert bad.status_code == 400 and "incorrect" in bad.json()["detail"]

    same = await client.post(
        "/auth/change-password",
        headers=h,
        json={"current_password": PW, "new_password": PW},
    )
    assert same.status_code == 400 and "different" in same.json()["detail"]

    ok = await client.post(
        "/auth/change-password",
        headers=h,
        json={"current_password": PW, "new_password": NEW_PW},
    )
    assert ok.status_code == 200

    # old token is now dead (other sessions signed out), new password works
    assert (await client.get("/auth/me", headers=h)).status_code == 401
    assert (await _login(client, PW)).status_code == 401
    assert (await _login(client, NEW_PW)).status_code == 200


# ── forgot / reset password ─────────────────────────────────────────────────


@pytest.mark.anyio
async def test_forgot_password_same_reply_for_unknown_email(client):
    await _register(client)
    known = await client.post(
        "/auth/forgot-password", json={"email": "tester@example.com"}
    )
    unknown = await client.post(
        "/auth/forgot-password", json={"email": "nobody@example.com"}
    )
    assert known.status_code == unknown.status_code == 200
    assert known.json() == unknown.json()  # no account enumeration
    assert (
        len(client.sent_mail) == 1
        and client.sent_mail[0]["to_email"] == "tester@example.com"
    )
    assert "/reset-password?token=" in client.sent_mail[0]["reset_url"]


@pytest.mark.anyio
async def test_reset_password_with_emailed_link(client):
    h = await _register(client)
    await client.post("/auth/forgot-password", json={"email": "tester@example.com"})
    token = client.sent_mail[0]["reset_url"].split("token=")[1]

    r = await client.post(
        "/auth/reset-password", json={"token": token, "new_password": NEW_PW}
    )
    assert r.status_code == 200
    assert (await _login(client, NEW_PW)).status_code == 200
    assert (
        await client.get("/auth/me", headers=h)
    ).status_code == 401  # old session dead


@pytest.mark.anyio
@pytest.mark.parametrize("token", ["garbage-token-xyz", None])
async def test_reset_password_bad_token(client, token):
    await _register(client)
    if token is None:  # a login token must not work as a reset token
        r = await _login(client, PW)
        token = r.json()["access_token"]
    r = await client.post(
        "/auth/reset-password", json={"token": token, "new_password": NEW_PW}
    )
    assert r.status_code == 400


@pytest.mark.anyio
async def test_reset_token_for_deleted_user(client):
    token = create_password_reset_token("64b000000000000000000001")
    r = await client.post(
        "/auth/reset-password", json={"token": token, "new_password": NEW_PW}
    )
    assert r.status_code == 400


@pytest.mark.anyio
async def test_reset_link_is_single_use(client):
    await _register(client)
    await client.post("/auth/forgot-password", json={"email": "tester@example.com"})
    token = client.sent_mail[0]["reset_url"].split("token=")[1]
    await client.post(
        "/auth/reset-password", json={"token": token, "new_password": NEW_PW}
    )
    again = await client.post(
        "/auth/reset-password", json={"token": token, "new_password": "Attacker999!"}
    )
    assert again.status_code == 400
    assert (await _login(client, NEW_PW)).status_code == 200


@pytest.mark.anyio
async def test_reset_link_dies_after_password_change(client):
    h = await _register(client)
    await client.post("/auth/forgot-password", json={"email": "tester@example.com"})
    token = client.sent_mail[0]["reset_url"].split("token=")[1]
    await client.post(
        "/auth/change-password",
        headers=h,
        json={"current_password": PW, "new_password": NEW_PW},
    )
    r = await client.post(
        "/auth/reset-password", json={"token": token, "new_password": "Other999!"}
    )
    assert r.status_code == 400


# ── delete account ──────────────────────────────────────────────────────────


@pytest.mark.anyio
async def test_delete_account_needs_password_and_removes_only_own_data(client):
    h = await _register(client)
    other_h = await _register(client, "other@example.com")
    me = (await client.get("/auth/me", headers=h)).json()["id"]
    other = (await client.get("/auth/me", headers=other_h)).json()["id"]
    await client.db.jobs.insert_many(
        [{"crawled_by": me, "title": "mine"}, {"crawled_by": other, "title": "theirs"}]
    )

    wrong = await client.request(
        "DELETE", "/users/account", headers=h, json={"password": "nope"}
    )
    assert wrong.status_code == 400
    assert await client.db.users.count_documents({}) == 2

    ok = await client.request(
        "DELETE", "/users/account", headers=h, json={"password": PW}
    )
    assert ok.status_code == 204
    assert await client.db.users.count_documents({"email": "tester@example.com"}) == 0
    assert await client.db.jobs.count_documents({"crawled_by": me}) == 0
    assert await client.db.jobs.count_documents({"crawled_by": other}) == 1  # untouched

    assert (await client.get("/auth/me", headers=h)).status_code == 401
    assert (await _login(client, PW)).status_code == 401
    # same email can sign up again afterwards
    assert (
        await client.post(
            "/auth/register",
            json={"name": "Riley", "email": "tester@example.com", "password": PW},
        )
    ).status_code == 201


# ── session / dependency edge cases ─────────────────────────────────────────


@pytest.mark.anyio
async def test_suspended_user_blocked(client):
    h = await _register(client)
    await client.db.users.update_one({}, {"$set": {"suspended": True}})
    assert (await client.get("/auth/me", headers=h)).status_code == 403
    assert (await _login(client, PW)).status_code == 403


@pytest.mark.anyio
@pytest.mark.parametrize("header", [{}, {"Authorization": "Bearer junk"}])
async def test_missing_or_bad_token(client, header):
    assert (await client.get("/auth/me", headers=header)).status_code in (401, 403)


# ── data summary copy ───────────────────────────────────────────────────────


@pytest.mark.anyio
async def test_data_summary_has_production_copy(client):
    headers = await _register(client)
    r = await client.get("/users/data-summary", headers=headers)
    assert r.status_code == 200
    body = r.json()
    text = body["roast"] + body["legal_note"]
    for bad in ("Pok", "not Google", "proper Privacy Policy", "not legal advice"):
        assert bad not in text
    assert "Privacy Policy" in body["legal_note"] and "Terms" in body["legal_note"]
    services = " ".join(body["third_party_services"])
    assert "JSearch" in services and "career boards" in services
