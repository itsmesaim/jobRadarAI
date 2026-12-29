"""AUDIT T2: an admin grant, through the real routes, shows up as one payment in Earnings."""

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from config import settings
from deps import get_current_user
from routes import admin

pytestmark = pytest.mark.anyio


@pytest.fixture
async def admin_client(mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "admin_email", "admin@example.com")
    app = FastAPI()
    app.include_router(admin.router, prefix="/adm")
    app.dependency_overrides[get_current_user] = lambda: {
        "_id": ObjectId(),
        "email": "admin@example.com",
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield client, mongo_db


async def _user(db) -> str:
    doc = await db.users.insert_one({"email": "riley@example.com", "name": "Riley"})
    return str(doc.inserted_id)


async def _one_payment(client, db, uid):
    report = (await client.get("/adm/earnings")).json()
    assert report["revenue_usd"] == 10.0
    assert [(p["payments"], p["credits_bought"]) for p in report["payers"]] == [
        (1, 500)
    ]
    user = await db.users.find_one({"_id": ObjectId(uid)})
    assert user["credits_topup"]["tokens"] == 500 * settings.credit_tokens


async def test_a_grant_is_one_payment_in_earnings(admin_client):
    client, db = admin_client
    uid = await _user(db)
    r = await client.post(
        f"/adm/users/{uid}/credits", json={"credits": 500, "paid_usd": 10}
    )
    assert r.status_code == 200
    await _one_payment(client, db, uid)


async def test_an_inbox_grant_sent_twice_is_still_one_payment(admin_client):
    client, db = admin_client
    uid = await _user(db)
    msg = await db.support_messages.insert_one(
        {"user_id": uid, "email": "riley@example.com", "status": "open"}
    )
    body = {"credits": 500, "paid_usd": 10, "key": "form-opened-once"}
    for _ in range(2):
        r = await client.post(f"/adm/inbox/{msg.inserted_id}/grant", json=body)
        assert r.status_code == 200, r.text
    await _one_payment(client, db, uid)
