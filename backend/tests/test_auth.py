"""Auth route tests against a throwaway database on the local MongoDB.

Run from backend/:  uv run --extra dev pytest
Needs mongod running (same MONGO_URI as dev). Uses the per-run test db from
conftest (jobradar_pytest_<pid>_<random>), dropped after each test, so the real
"jobradar" db is never touched.
"""

import httpx
import pytest
from fastapi import FastAPI

import database
from config import settings
from core import rate_limit
from routes import auth

from tests.conftest import TEST_DB

USER = {
    "name": "Riley Tester",
    "email": "tester@example.com",
    "password": "TestPass123!",
}


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def client(monkeypatch):
    monkeypatch.setattr(settings, "mongo_db", TEST_DB)
    rate_limit._hits.clear()
    await database.connect_to_mongo()
    db = database.get_database()
    assert db.name == TEST_DB and TEST_DB.startswith(
        "jobradar_pytest_"
    )  # never drop a real db
    await db.client.drop_database(TEST_DB)
    await db.users.create_index("email", unique=True)

    app = FastAPI()
    app.include_router(auth.router)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c

    await db.client.drop_database(TEST_DB)
    await database.close_mongo_connection()


async def _register(client):
    return await client.post("/auth/register", json=USER)


@pytest.mark.anyio
async def test_register_returns_token(client):
    r = await _register(client)
    assert r.status_code == 201
    assert r.json()["access_token"]


@pytest.mark.anyio
async def test_duplicate_register_is_409(client):
    await _register(client)
    r = await _register(client)
    assert r.status_code == 409
    assert "Forgot password" in r.json()["detail"]


@pytest.mark.anyio
async def test_login_ok_and_me(client):
    await _register(client)
    r = await client.post(
        "/auth/login",
        json={"email": USER["email"].upper(), "password": USER["password"]},
    )
    assert r.status_code == 200
    token = r.json()["access_token"]
    me = await client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["email"] == USER["email"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "email,password",
    [
        (USER["email"], "WrongPass999!"),  # wrong password
        ("nobody@example.com", USER["password"]),  # unknown email
    ],
)
async def test_bad_credentials_same_401_message(client, email, password):
    """Wrong password and unknown email must look identical (no account enumeration),
    and carry the detail the login page shows in its error toast."""
    await _register(client)
    r = await client.post("/auth/login", json={"email": email, "password": password})
    assert r.status_code == 401
    assert r.json()["detail"] == "Invalid email or password"


@pytest.mark.anyio
async def test_me_without_token_is_401(client):
    r = await client.get("/auth/me")
    assert r.status_code == 401


@pytest.mark.anyio
async def test_login_rate_limited_after_10(client):
    await _register(client)
    bad = {"email": USER["email"], "password": "WrongPass999!"}
    codes = [
        (await client.post("/auth/login", json=bad)).status_code for _ in range(11)
    ]
    assert codes[:10] == [401] * 10
    assert codes[10] == 429
