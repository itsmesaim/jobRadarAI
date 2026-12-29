"""Batch 4, server side: the price before a re-score (U8), Undo for "Not for me" (U7) and
one-step, once-only credit grants from a message (A4)."""

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from config import settings
from deps import get_current_user
from routes import admin, jobs
from services import ai_credits

ADMIN = {"_id": ObjectId(), "email": "boss@example.com"}


def _client(router, user):
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_current_user] = lambda: user
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    )


@pytest.mark.anyio
async def test_the_rescore_quote_counts_what_would_be_scored(mongo_db, monkeypatch):
    async def est(*a):
        return {"credits": 4}

    monkeypatch.setattr(ai_credits, "estimate_credits", est)
    uid = ObjectId()
    mine = {"crawled_by": str(uid), "title": "Dev"}
    await mongo_db.jobs.insert_many(
        [
            {**mine, f"status_{uid}": "SAVED"},
            {**mine, f"status_{uid}": "APPLIED"},
            {**mine, f"status_{uid}": "APPLIED", f"hidden_{uid}": True},
            {**mine, f"status_{uid}": "NEW"},
            {"crawled_by": "someone else", f"status_{uid}": "SAVED"},
        ]
    )
    async with _client(jobs.router, {"_id": uid}) as c:
        r = await c.get("/jobs/rate-all/quote?scope=saved")
    assert r.json() == {"jobs": 2, "credits": 8}, r.text


@pytest.mark.anyio
async def test_an_undone_hide_brings_the_job_back_without_its_reason(
    mongo_db, monkeypatch
):
    async def nothing(*a):
        return None

    monkeypatch.setattr(jobs, "regenerate_calibration_notes", nothing)
    uid = ObjectId()
    job = await mongo_db.jobs.insert_one(
        {"crawled_by": str(uid), "title": "Dev", "company": "Acme", "source": "lever"}
    )
    async with _client(jobs.router, {"_id": uid}) as c:
        url = f"/jobs/{job.inserted_id}"
        assert (await c.delete(f"{url}?reason=salary")).status_code == 200
        assert (await c.get("/jobs")).json()["jobs"] == []
        assert (await c.post(f"{url}/unhide")).status_code == 200
        assert [j["title"] for j in (await c.get("/jobs")).json()["jobs"]] == ["Dev"]
    doc = await mongo_db.jobs.find_one({})
    assert not (doc.get("rating_feedback") or {}).get(str(uid), {}).get("comment")
    async with _client(jobs.router, {"_id": ObjectId()}) as c:
        assert (await c.post(f"{url}/unhide")).status_code == 404


@pytest.fixture
async def inbox(mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "admin_email", ADMIN["email"])
    monkeypatch.setattr(admin, "_require_admin", lambda u: None)
    mail = {"works": False, "sent": []}

    async def deliver(to, subject, text):
        if not mail["works"]:
            return 0
        mail["sent"].append(text)
        return 1

    monkeypatch.setattr(admin, "_deliver", deliver)
    monkeypatch.setattr(
        settings, "smtp_host", ""
    )  # even the check for it must not matter
    uid = ObjectId()
    await mongo_db.users.insert_one({"_id": uid, "email": "a@x.com"})
    msg = await mongo_db.support_messages.insert_one(
        {"user_id": str(uid), "email": "a@x.com", "status": "open"}
    )

    async def balance():
        user = await mongo_db.users.find_one({"_id": uid})
        return user.get("credits_topup", {}).get("tokens", 0) // settings.credit_tokens

    async with _client(admin.router, ADMIN) as c:
        yield c, f"/inbox/{msg.inserted_id}/grant", mail, balance, mongo_db


@pytest.mark.anyio
async def test_a_grant_is_added_once_and_the_email_is_reported_apart(inbox):
    c, url, mail, balance, db = inbox
    body = {"credits": 500, "months": 1, "paid_usd": 5, "key": "k-12345678"}
    r = await c.post(url, json=body)
    assert (r.status_code, r.json()) == (200, {"email_sent": False}), r.text
    assert (await db.support_messages.find_one({}))["status"] == "open"

    mail["works"] = True
    assert (await c.post(url, json=body)).json() == {"email_sent": True}
    assert (await c.post(url, json=body)).json() == {"email_sent": True}
    assert await balance() == 500
    assert await db.customer_payments.count_documents({}) == 1
    assert len(mail["sent"]) == 1 and "500 AI credits" in mail["sent"][0]
    assert (await db.support_messages.find_one({}))["status"] == "done"


@pytest.mark.anyio
async def test_a_grant_that_failed_can_be_pressed_again(inbox, monkeypatch):
    from services import limits

    c, url, mail, balance, _ = inbox
    mail["works"] = True
    real = limits.add_topup

    async def broken(*a):
        raise RuntimeError("database away")

    body = {"credits": 500, "key": "k-87654321"}
    monkeypatch.setattr(limits, "add_topup", broken)
    with pytest.raises(RuntimeError):
        await c.post(url, json=body)
    monkeypatch.setattr(limits, "add_topup", real)
    assert (await c.post(url, json=body)).status_code == 200
    assert await balance() == 500
