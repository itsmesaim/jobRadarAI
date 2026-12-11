"""Announcements (downtime, features, sales) and consent-based promo email."""

from datetime import datetime, timedelta, timezone

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from config import settings
from deps import get_current_user
from routes import admin as admin_routes
from routes import announcements as ann_routes
from routes import support as support_routes


@pytest.fixture
async def env(mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "admin_email", "admin@example.com")
    monkeypatch.setattr(settings, "jwt_secret", "x" * 40)
    uid, aid = ObjectId(), ObjectId()
    await mongo_db.users.insert_many(
        [
            {"_id": uid, "email": "u@example.com", "name": "U"},
            {"_id": aid, "email": "admin@example.com", "name": "A"},
        ]
    )
    who = {"id": aid}

    async def current():
        return await mongo_db.users.find_one({"_id": who["id"]})

    app = FastAPI()
    app.include_router(ann_routes.router)
    app.include_router(support_routes.router)
    app.include_router(admin_routes.router, prefix="/adm")
    app.dependency_overrides[get_current_user] = current
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as c:
        yield c, mongo_db, who, uid, aid


def _new(**kw):
    return {
        "title": "Planned maintenance",
        "body": "Down 2am to 3am.",
        "kind": "downtime",
        **kw,
    }


@pytest.mark.anyio
async def test_user_sees_active_announcement_and_can_dismiss(env):
    c, db, who, uid, aid = env
    assert (await c.post("/adm/announcements", json=_new())).status_code == 200
    who["id"] = uid
    got = (await c.get("/announcements/active")).json()["announcements"]
    assert [a["title"] for a in got] == ["Planned maintenance"]
    assert (await c.post(f"/announcements/{got[0]['id']}/dismiss")).status_code == 200
    assert (await c.get("/announcements/active")).json()["announcements"] == []


@pytest.mark.anyio
async def test_schedule_and_toggle_control_visibility(env):
    c, db, who, uid, aid = env
    now = datetime.now(timezone.utc)
    future = (now + timedelta(days=1)).isoformat()
    past = (now - timedelta(days=1)).isoformat()
    await c.post("/adm/announcements", json=_new(title="Later", starts_at=future))
    await c.post("/adm/announcements", json=_new(title="Over", ends_at=past))
    r = await c.post("/adm/announcements", json=_new(title="Live"))
    live_id = r.json()["id"]
    who["id"] = uid
    got = (await c.get("/announcements/active")).json()["announcements"]
    assert [a["title"] for a in got] == ["Live"]
    who["id"] = aid
    await c.patch(f"/adm/announcements/{live_id}", json={"active": False})
    who["id"] = uid
    assert (await c.get("/announcements/active")).json()["announcements"] == []


@pytest.mark.anyio
async def test_validation_and_admin_only(env):
    c, db, who, uid, aid = env
    bad_link = await c.post(
        "/adm/announcements", json=_new(link_url="javascript:alert(1)")
    )
    assert bad_link.status_code == 422
    assert (
        await c.post("/adm/announcements", json=_new(kind="spam"))
    ).status_code == 422
    assert (await c.post("/adm/announcements", json=_new(title=" "))).status_code == 422
    ok = await c.post("/adm/announcements", json=_new(link_url="/settings"))
    assert ok.status_code == 200
    who["id"] = uid
    assert (await c.post("/adm/announcements", json=_new())).status_code == 403
    assert (await c.get("/adm/announcements")).status_code == 403


@pytest.mark.anyio
async def test_marketing_opt_in_toggle(env):
    c, db, who, uid, aid = env
    who["id"] = uid
    assert (await c.get("/support/marketing")).json() == {"opt_in": False}
    await c.put("/support/marketing", json={"opt_in": True})
    assert (await c.get("/support/marketing")).json() == {"opt_in": True}


@pytest.fixture
def sent(monkeypatch):
    out = []
    monkeypatch.setattr(
        admin_routes, "send_admin_message_email", lambda **k: out.append(k)
    )
    monkeypatch.setattr(admin_routes, "smtp_configured", lambda: True)
    return out


@pytest.mark.anyio
async def test_promo_goes_only_to_opted_in_with_unsubscribe_link(env, sent):
    c, db, who, uid, aid = env
    await db.users.update_one({"_id": uid}, {"$set": {"marketing_opt_in": True}})
    base = {
        "audience": "all",
        "category": "promo",
        "subject": "Sale",
        "body": "20% off",
    }
    prev = (await c.post("/adm/mail/send", json={**base, "dry_run": True})).json()
    assert prev["recipients"] == 1
    r = await c.post("/adm/mail/send", json={**base, "confirm_count": 1})
    assert r.status_code == 200
    assert [m["to_email"] for m in sent] == ["u@example.com"]
    assert "unsubscribe" in sent[0]["body"].lower() and "token=" in sent[0]["body"]


@pytest.mark.anyio
async def test_notice_goes_to_everyone_without_unsubscribe(env, sent):
    c, db, who, uid, aid = env
    base = {
        "audience": "all",
        "category": "notice",
        "subject": "Downtime",
        "body": "2am",
    }
    r = await c.post("/adm/mail/send", json={**base, "confirm_count": 2})
    assert r.status_code == 200 and len(sent) == 2
    assert "unsubscribe" not in sent[0]["body"].lower()


@pytest.mark.anyio
async def test_unsubscribe_link_turns_marketing_off(env, sent):
    c, db, who, uid, aid = env
    await db.users.update_one({"_id": uid}, {"$set": {"marketing_opt_in": True}})
    await c.post(
        "/adm/mail/send",
        json={
            "audience": "all",
            "category": "promo",
            "subject": "S",
            "body": "b",
            "confirm_count": 1,
        },
    )
    token = sent[0]["body"].split("token=")[1].split()[0]
    r = await c.get(f"/support/unsubscribe?token={token}")
    assert r.status_code == 200 and "unsubscribed" in r.text.lower()
    assert (await db.users.find_one({"_id": uid}))["marketing_opt_in"] is False
    assert (await c.get("/support/unsubscribe?token=garbage")).status_code == 400
