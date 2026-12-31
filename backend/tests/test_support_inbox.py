"""In-app support inbox: users send a report, admin handles it in the panel."""

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from config import settings
from deps import get_current_user
from routes import admin as admin_routes
from routes import support as support_routes


@pytest.fixture
async def env(mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "admin_email", "admin@example.com")
    uid, aid = ObjectId(), ObjectId()
    await mongo_db.users.insert_many(
        [
            {"_id": uid, "email": "u@example.com", "name": "U"},
            {"_id": aid, "email": "admin@example.com", "name": "A"},
        ]
    )
    who = {"id": uid}

    async def current():
        return await mongo_db.users.find_one({"_id": who["id"]})

    app = FastAPI()
    app.include_router(support_routes.router)
    app.include_router(admin_routes.router, prefix="/adm")
    app.dependency_overrides[get_current_user] = current
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as c:
        yield c, mongo_db, who, uid, aid


@pytest.mark.anyio
async def test_user_sends_message_admin_sees_and_closes_it(env):
    c, db, who, uid, aid = env
    r = await c.post(
        "/support/messages",
        json={"kind": "more_credits", "message": "Need more please"},
    )
    assert r.status_code == 200
    who["id"] = aid
    box = (await c.get("/adm/inbox")).json()
    assert box["open_count"] == 1
    m = box["messages"][0]
    assert m["email"] == "u@example.com" and m["kind"] == "more_credits"
    assert m["status"] == "open"
    done = await c.patch(f"/adm/inbox/{m['id']}", json={"status": "done"})
    assert done.status_code == 200
    assert (await c.get("/adm/inbox")).json()["open_count"] == 0


@pytest.mark.anyio
async def test_message_validation_and_daily_limit(env):
    c, *_ = env
    assert (
        await c.post("/support/messages", json={"kind": "bug", "message": "  "})
    ).status_code == 422
    assert (
        await c.post("/support/messages", json={"kind": "nope", "message": "x"})
    ).status_code == 422
    assert (
        await c.post("/support/messages", json={"kind": "bug", "message": "x" * 3000})
    ).status_code == 422
    for _ in range(5):
        assert (
            await c.post("/support/messages", json={"kind": "bug", "message": "hi"})
        ).status_code == 200
    assert (
        await c.post("/support/messages", json={"kind": "bug", "message": "hi"})
    ).status_code == 429


@pytest.mark.anyio
async def test_inbox_and_system_log_are_admin_only(env):
    c, *_ = env
    assert (await c.get("/adm/inbox")).status_code == 403
    assert (await c.get("/adm/system-log")).status_code == 403


@pytest.mark.anyio
async def test_system_log_lists_source_alerts_and_failed_crawls(env):
    from services import source_errors as se

    c, db, who, uid, aid = env
    await db.source_alerts.insert_one({"_id": "jooble:2026-12-09", "kind": "quota"})
    await se.record_crawl_status(
        str(uid), [{"source": "indeed", "kind": "rate_limit"}], 0
    )
    who["id"] = aid
    log = (await c.get("/adm/system-log")).json()
    assert log["source_alerts"][0]["source"] == "jooble"
    assert log["source_alerts"][0]["kind"] == "quota"
    fc = log["failed_crawls"][0]
    assert fc["email"] == "u@example.com"
    assert fc["errors"] == [{"source": "indeed", "kind": "rate_limit"}]


# ── billing, health and audit endpoints ──────────────────────────────────────
@pytest.mark.anyio
async def test_billing_endpoints_admin_only_and_topup_is_logged(env):
    c, db, who, uid, aid = env
    assert (await c.get("/adm/billing")).status_code == 403
    assert (await c.get("/adm/health-report")).status_code == 403
    who["id"] = aid
    r = await c.post(
        "/adm/billing/openai/topup", json={"amount_usd": 20, "note": "card"}
    )
    assert r.status_code == 200
    await c.put(
        "/adm/billing/prices",
        json={
            "provider": "openai",
            "model": "gpt-5.4-nano",
            "input_per_m": 0.2,
            "output_per_m": 1.25,
        },
    )
    b = (await c.get("/adm/billing")).json()
    row = b["providers"][0]
    assert row["provider"] == "openai" and row["remaining_usd"] == 20
    assert any(
        p["provider"] == "openai"
        and p["model"] == "gpt-5.4-nano"
        and p["input_per_m"] == 0.2
        and p["output_per_m"] == 1.25
        and p["embedding_per_m"] == 0.0
        for p in b["prices"]
    )
    assert (
        await c.post("/adm/billing/openai/topup", json={"amount_usd": 0})
    ).status_code == 422
    log = (await c.get("/adm/system-log")).json()
    assert any(
        "openai" in a["detail"] and a["action"] == "billing_topup" for a in log["audit"]
    )


@pytest.mark.anyio
async def test_health_report_shape_never_leaks_keys(env, monkeypatch):
    c, db, who, uid, aid = env
    monkeypatch.setattr(settings, "openai_api_key", "sk-secret-value")
    who["id"] = aid
    h = (await c.get("/adm/health-report")).json()
    assert h["database"]["ok"] is True
    assert h["providers"]["openai"] is True
    assert "sk-secret-value" not in str(h)
    assert h["overall"] in ("ok", "warn", "bad")
    assert set(h) >= {
        "database",
        "smtp",
        "providers",
        "job_sources",
        "scheduler",
        "inbox_open",
        "billing",
        "overall",
    }


# ── admin mail ───────────────────────────────────────────────────────────────
@pytest.fixture
def sent_mail(monkeypatch):
    sent = []
    monkeypatch.setattr(
        admin_routes, "send_admin_message_email", lambda **k: sent.append(k)
    )
    monkeypatch.setattr(admin_routes, "smtp_configured", lambda: True)
    return sent


@pytest.mark.anyio
async def test_reply_emails_user_marks_done_and_is_logged(env, sent_mail):
    c, db, who, uid, aid = env
    await c.post("/support/messages", json={"kind": "bug", "message": "It broke"})
    who["id"] = aid
    mid = (await c.get("/adm/inbox")).json()["messages"][0]["id"]
    r = await c.post(f"/adm/inbox/{mid}/reply", json={"body": "Fixed, thanks"})
    assert r.status_code == 200
    assert (
        sent_mail[0]["to_email"] == "u@example.com" and "Fixed" in sent_mail[0]["body"]
    )
    box = (await c.get("/adm/inbox?show=all")).json()["messages"][0]
    assert box["status"] == "done" and box["replies"][0]["body"] == "Fixed, thanks"
    assert (
        await c.post(f"/adm/inbox/{mid}/reply", json={"body": " "})
    ).status_code == 422


@pytest.mark.anyio
async def test_mail_unconfigured_smtp_gives_clear_error(env, monkeypatch):
    c, db, who, uid, aid = env
    monkeypatch.setattr(admin_routes, "smtp_configured", lambda: False)
    who["id"] = aid
    r = await c.post(
        "/adm/mail/send",
        json={"audience": "user", "user_id": str(uid), "subject": "s", "body": "b"},
    )
    assert r.status_code == 503 and "email" in r.json()["detail"].lower()


@pytest.mark.anyio
async def test_mail_single_user_and_admin_only(env, sent_mail):
    c, db, who, uid, aid = env
    body = {
        "audience": "user",
        "user_id": str(uid),
        "subject": "Hello",
        "body": "Hi there",
    }
    assert (await c.post("/adm/mail/send", json=body)).status_code == 403
    who["id"] = aid
    assert (await c.post("/adm/mail/send", json=body)).status_code == 200
    assert [m["to_email"] for m in sent_mail] == ["u@example.com"]
    log = (await c.get("/adm/mail/log")).json()["mail"]
    assert log[0]["subject"] == "Hello" and log[0]["recipients"] == 1


@pytest.mark.anyio
async def test_broadcast_needs_matching_confirm_and_skips_suspended(env, sent_mail):
    c, db, who, uid, aid = env
    await db.users.insert_many(
        [
            {"_id": ObjectId(), "email": "a@example.com"},
            {"_id": ObjectId(), "email": "gone@example.com", "suspended": True},
        ]
    )
    who["id"] = aid
    base = {"audience": "all", "subject": "News", "body": "Update"}
    prev = (await c.post("/adm/mail/send", json={**base, "dry_run": True})).json()
    assert prev["recipients"] == 3 and sent_mail == []  # u, admin, a (not suspended)
    bad = await c.post("/adm/mail/send", json={**base, "confirm_count": 99})
    assert bad.status_code == 422 and sent_mail == []
    ok = await c.post("/adm/mail/send", json={**base, "confirm_count": 3})
    assert ok.status_code == 200
    assert sorted(m["to_email"] for m in sent_mail) == [
        "a@example.com",
        "admin@example.com",
        "u@example.com",
    ]


# ── overview ─────────────────────────────────────────────────────────────────
@pytest.mark.anyio
async def test_overview_numbers(env):
    from datetime import datetime, timedelta, timezone

    from services import ai_billing as bill

    c, db, who, uid, aid = env
    now = datetime.now(timezone.utc)
    await db.users.update_one(
        {"_id": uid},
        {
            "$set": {
                "created_at": now - timedelta(days=2),
                "last_active_at": now,
                "cv": {"x": 1},
                "usage": {"ai_month": {"total_tokens": 5000}},
                "credits_topup": {"tokens": 100000, "used": 40000},
            }
        },
    )
    await db.users.update_one(
        {"_id": aid}, {"$set": {"created_at": now - timedelta(days=40)}}
    )
    await db.jobs.insert_one({"crawled_by": str(uid), "crawled_at": now, "title": "t"})
    await bill.set_price("openai", "m", input_per_m=1, output_per_m=1)
    await bill.record_spend("openai", "m", prompt_tokens=1_000_000, completion_tokens=0)
    # One charge this month counts; last month's does not, nor does the stale counter.
    await db.ai_usage_log.insert_many(
        [
            {"user_id": str(uid), "at": now, "credits_charged": 7},
            {
                "user_id": str(aid),
                "at": now - timedelta(days=40),
                "credits_charged": 99,
            },
        ]
    )
    who["id"] = aid
    o = (await c.get("/adm/overview")).json()
    assert o["users"]["total"] == 2 and o["users"]["new_7d"] == 1
    assert o["users"]["active_24h"] == 1 and o["users"]["with_cv"] == 1
    assert o["jobs"]["total"] == 1 and o["jobs"]["new_24h"] == 1
    assert o["ai"]["spend_by_day"][-1]["cost_usd"] == 1.0
    assert len(o["ai"]["spend_by_day"]) == 14
    assert o["ai"]["by_model"][0]["model"] == "m"
    assert [u["email"] for u in o["ai"]["top_users"]] == ["u@example.com"]
    assert o["ai"]["top_users"][0]["tokens"] == 7 * o["credits"]["token_per_credit"]
    assert (
        o["credits"]["granted_tokens"] == 100000
        and o["credits"]["remaining_tokens"] == 60000
    )
    assert o["uptime_seconds"] >= 0
    who["id"] = uid
    assert (await c.get("/adm/overview")).status_code == 403


# ── AI events, chat routing config, export ───────────────────────────────────
@pytest.mark.anyio
async def test_ai_events_endpoint_and_chat_routing_config(env):
    from services import ai_events

    c, db, who, uid, aid = env
    await ai_events.log_event(
        "ai_failure",
        operation="cv_upload",
        user={"_id": uid, "email": "u@example.com"},
        detail="ValueError: bad pdf",
    )
    await ai_events.log_event(
        "chat_escalated",
        operation="chat",
        reasons=["asks for negotiat"],
        to_model="big",
    )
    assert (await c.get("/adm/ai-events")).status_code == 403
    who["id"] = aid
    r = (await c.get("/adm/ai-events")).json()
    assert r["summary"]["failures"] == 1 and r["summary"]["escalations"] == 1
    assert {e["kind"] for e in r["events"]} == {"ai_failure", "chat_escalated"}
    only = (await c.get("/adm/ai-events?kind=ai_failure")).json()["events"]
    assert [e["operation"] for e in only] == ["cv_upload"]

    assert (await c.get("/adm/chat-routing")).json() == {"enabled": False, "strong": {}}
    put = await c.put(
        "/adm/chat-routing", json={"enabled": True, "strong": {"OpenAI": "gpt-big"}}
    )
    assert put.status_code == 200
    assert (await c.get("/adm/chat-routing")).json() == {
        "enabled": True,
        "strong": {"openai": "gpt-big"},
    }


@pytest.mark.anyio
async def test_export_csv_json_admin_only_and_formula_safe(env):
    from services import ai_events

    c, db, who, uid, aid = env
    await ai_events.log_event("ai_failure", operation="chat", detail='=HYPERLINK("x")')
    assert (await c.get("/adm/export/ai_events")).status_code == 403
    who["id"] = aid
    r = await c.get("/adm/export/ai_events?format=csv")
    assert r.status_code == 200 and "text/csv" in r.headers["content-type"]
    assert "attachment" in r.headers["content-disposition"]
    lines = r.text.strip().splitlines()
    assert lines[0].startswith("at,kind,operation")
    assert "'=HYPERLINK" in r.text and ",=HYPERLINK" not in r.text
    j = (await c.get("/adm/export/ai_events?format=json")).json()
    assert j[0]["operation"] == "chat"
    assert (await c.get("/adm/export/nope")).status_code == 404
    for name in ("audit", "mail", "inbox", "ai_spend", "users"):
        assert (await c.get(f"/adm/export/{name}?format=csv")).status_code == 200
    users = (await c.get("/adm/export/users?format=csv")).text
    assert "password" not in users.lower() and "u@example.com" in users


# ── Admin console: version, log period, model requests ───────────────────────
@pytest.mark.anyio
async def test_overview_shows_the_running_commit_and_open_model_requests(
    env, monkeypatch
):
    from services import runtime

    c, db, who, uid, aid = env
    who["id"] = aid
    one = {"hash": "abc1234", "subject": "Fix it", "at": "2026-12-30T10:00:00+00:00"}
    monkeypatch.setattr(runtime, "COMMITS", [one])
    await db.users.update_one(
        {"_id": uid}, {"$set": {"rating_model_request": {"model": "claude-opus"}}}
    )
    o = (await c.get("/adm/overview")).json()
    assert o["commit"] == one and o["model_requests"] == 1
    assert (await c.get("/adm/health-report")).json()["commits"] == [one]
    monkeypatch.setattr(runtime, "COMMITS", [])
    assert (await c.get("/adm/overview")).json()["commit"] is None


def test_commits_are_read_from_git_and_empty_without_it(tmp_path):
    from services import runtime

    assert runtime.read_commits(tmp_path) == []  # not a checkout: no crash


@pytest.mark.anyio
async def test_system_log_period_leaves_older_entries_out(env):
    from datetime import datetime, timedelta, timezone

    c, db, who, uid, aid = env
    who["id"] = aid
    now = datetime.now(timezone.utc)
    for age in (1, 20):
        at = now - timedelta(days=age)
        await db.admin_log.insert_one({"at": at, "action": "x", "detail": str(age)})
        await db.mail_log.insert_one({"at": at, "subject": str(age), "recipients": 1})
        await db.source_alerts.insert_one({"_id": f"jsearch:{at:%Y-%m-%d}"})
    week = (await c.get("/adm/system-log?days=7")).json()
    assert [a["detail"] for a in week["audit"]] == ["1"]
    assert [m["subject"] for m in week["mail"]] == ["1"]
    assert len(week["source_alerts"]) == 1
    everything = (await c.get("/adm/system-log")).json()
    assert len(everything["audit"]) == 2 and len(everything["source_alerts"]) == 2


@pytest.mark.anyio
async def test_admin_can_dismiss_one_model_request(env):
    c, db, who, uid, aid = env
    ask = {"model": "claude-opus", "note": ""}
    await db.users.update_one(
        {"_id": uid},
        {"$set": {"rating_model_request": ask, "apply_pack_model_request": ask}},
    )
    url = f"/adm/users/{uid}/model-request?purpose=rating"
    assert (await c.delete(url)).status_code == 403
    who["id"] = aid
    assert (await c.delete(url)).status_code == 200
    u = await db.users.find_one({"_id": uid})
    assert "rating_model_request" not in u and u["apply_pack_model_request"] == ask
    assert (
        await c.delete("/adm/users/nope/model-request?purpose=rating")
    ).status_code == 404
