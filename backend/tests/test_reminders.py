"""Job-alert emails (job_reminders + email HTML) and the notification bell."""

from datetime import datetime, timedelta, timezone

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from config import settings
from deps import get_current_user
from routes import users as users_routes
from services import email as email_mod
from services import job_reminders as jr

NOW = datetime.now(timezone.utc)


@pytest.fixture
async def env(mongo_db, monkeypatch):
    sent = []
    monkeypatch.setattr(settings, "job_reminder_min_score", 8)
    monkeypatch.setattr(settings, "job_reminder_min_jobs", 2)
    monkeypatch.setattr(settings, "job_reminder_max_per_day", 2)
    monkeypatch.setattr(jr, "smtp_configured", lambda: True)
    monkeypatch.setattr(jr, "send_apply_reminder_email", lambda **kw: sent.append(kw))
    user = {"_id": ObjectId(), "email": "tester@example.com", "name": "Riley", "cv": {}}
    await mongo_db.users.insert_one(user)
    return mongo_db, user, sent


async def _job(db, uid, score, **extra):
    doc = {
        "crawled_by": uid,
        "title": f"Job {score}",
        "url": "https://jobs.example.com/x",
        "ratings": {uid: {"score": score, "rated_at": NOW}},
        **extra,
    }
    await db.jobs.insert_one(doc)


# ── reminder emails ─────────────────────────────────────────────────────────


@pytest.mark.anyio
async def test_reminder_lists_only_new_visible_high_scores(env):
    db, user, sent = env
    uid = str(user["_id"])
    await _job(db, uid, 9)
    await _job(db, uid, 8)
    await _job(db, uid, 7)  # below threshold
    await _job(db, uid, 10, **{f"status_{uid}": "APPLIED"})  # already applied
    await _job(db, uid, 10, **{f"hidden_{uid}": True})  # hidden by user
    await _job(db, str(ObjectId()), 10)  # someone else's job

    out = await jr._try_send_reminder_for_user(user)
    assert out["sent"] is True
    assert [j["score"] for j in sent[0]["jobs"]] == [9, 8]  # highest first
    assert sent[0]["total_count"] == 2


@pytest.mark.anyio
async def test_reminder_skips(env, monkeypatch):
    db, user, sent = env
    uid = str(user["_id"])
    await _job(db, uid, 9)
    assert (await jr._try_send_reminder_for_user(user))["skipped"] == "not_enough_jobs"

    await _job(db, uid, 9)
    off = {**user, "email_reminders_enabled": False}
    assert (await jr._try_send_reminder_for_user(off))["skipped"] == "disabled"

    monkeypatch.setattr(jr, "smtp_configured", lambda: False)
    assert (await jr._try_send_reminder_for_user(user))[
        "skipped"
    ] == "smtp_not_configured"
    assert sent == []


@pytest.mark.anyio
async def test_reminder_daily_cap(env):
    db, user, sent = env
    uid = str(user["_id"])
    results = []
    for _ in range(3):
        await _job(db, uid, 9)  # fresh, never-mailed jobs each round, so
        await _job(db, uid, 9)  # only the daily cap can stop the 3rd send
        fresh = await db.users.find_one({"_id": user["_id"]})
        results.append(await jr._try_send_reminder_for_user(fresh))
    assert [r.get("sent") or r.get("skipped") for r in results] == [
        True,
        True,
        "daily_cap",
    ]


@pytest.mark.anyio
async def test_reminder_skips_stale_jobs(env):
    db, user, sent = env
    uid = str(user["_id"])
    old = (NOW - timedelta(days=60)).isoformat()
    await _job(db, uid, 9, posted_at=old)
    await _job(db, uid, 9, posted_at=old)
    out = await jr._try_send_reminder_for_user(user)
    assert out.get("skipped") == "not_enough_jobs"


@pytest.mark.parametrize(
    "tz,utc_hour,due",
    [
        ("UTC", 9, True),
        ("UTC", 10, False),
        ("Asia/Karachi", 4, True),  # 09:00 local
        ("Not/AZone", 9, True),  # bad tz falls back to UTC
    ],
)
def test_reminder_slot_in_user_timezone(monkeypatch, tz, utc_hour, due):
    monkeypatch.setattr(settings, "job_reminder_hours_utc", "9,14,19")
    now = datetime(2026, 12, 7, utc_hour, 5, tzinfo=timezone.utc)
    assert jr._is_users_reminder_slot({"timezone": tz}, now) is due


def test_reminder_hours_parsing(monkeypatch):
    monkeypatch.setattr(settings, "job_reminder_hours_utc", " 8, x, 25, 17 ")
    assert jr._parse_reminder_hours() == [8, 17]
    monkeypatch.setattr(settings, "job_reminder_hours_utc", "nonsense")
    assert jr._parse_reminder_hours() == [9, 14, 19]


@pytest.mark.anyio
async def test_reminder_passes_digest_header_numbers(env):
    db, user, sent = env
    uid = str(user["_id"])
    await _job(db, uid, 9, crawled_at=NOW)  # new today
    await _job(
        db,
        uid,
        9,
        crawled_at=NOW - timedelta(days=3),
        posted_at=(NOW - timedelta(days=2)).isoformat(),
    )
    await _job(
        db,
        uid,
        5,
        **{f"status_{uid}": "APPLIED", f"status_at_{uid}": NOW - timedelta(days=2)},
    )
    await _job(
        db,
        uid,
        5,
        **{f"status_{uid}": "APPLIED", f"status_at_{uid}": NOW - timedelta(days=20)},
    )
    await jr._try_send_reminder_for_user(user)
    kw = sent[0]
    assert (kw["new_today"], kw["applied_this_week"]) == (1, 1)
    assert kw["slot"] in ("Morning", "Afternoon", "Evening")
    assert sorted(
        j["posted_days"] for j in kw["jobs"] if j["posted_days"] is not None
    ) == [2]
    assert [j["score"] for j in kw["jobs"]] == [9, 9]  # selection unchanged


def test_reminder_email_is_multipart_text_and_html(monkeypatch):
    out = []
    monkeypatch.setattr(email_mod, "smtp_configured", lambda: True)
    monkeypatch.setattr(email_mod, "_send_email", out.append)
    monkeypatch.setattr(settings, "smtp_from_email", "noreply@example.com")
    email_mod.send_apply_reminder_email(
        to_email="tester@example.com",
        user_name="Riley",
        total_count=3,
        min_score=8,
        dashboard_url="https://app.example.com/",
        jobs=[
            {
                "id": "abc",
                "title": "<b>Dev</b>",
                "company": "A&B",
                "score": 9,
                "url": "https://jobs.example.com/1",
                "top_strength": "Python",
            }
        ],
    )
    msg = out[0]
    assert msg["Subject"] == "Apply soon: 1 top matches (+2 more) scoring 8+/10"
    text = msg.get_body(("plain",)).get_content()
    html = msg.get_body(("html",)).get_content()
    assert "Open apply pack: https://app.example.com/jobs/abc" in text
    assert "&lt;b&gt;Dev&lt;/b&gt;" in html and "<b>Dev" not in html


@pytest.mark.anyio
async def test_reminder_never_repeats_a_mailed_job(env):
    db, user, sent = env
    uid = str(user["_id"])
    await _job(db, uid, 9, title="A")
    await _job(db, uid, 8, title="B")
    assert (await jr._try_send_reminder_for_user(user))["sent"] is True

    out = await jr._try_send_reminder_for_user(
        await db.users.find_one({"_id": user["_id"]})
    )
    assert out.get("skipped") == "nothing_new" and len(sent) == 1

    await _job(db, uid, 10, title="C")
    await _job(db, uid, 8, title="D")
    await jr._try_send_reminder_for_user(await db.users.find_one({"_id": user["_id"]}))
    assert [j["title"] for j in sent[1]["jobs"]] == ["C", "D"]  # A, B not repeated
    assert sent[1]["total_count"] == 4  # header still counts every unapplied match


@pytest.mark.anyio
async def test_reminder_orders_highest_then_newest(env):
    db, user, sent = env
    uid = str(user["_id"])
    await _job(db, uid, 9, title="old 9", crawled_at=NOW - timedelta(days=3))
    await _job(db, uid, 9, title="new 9", crawled_at=NOW)
    await _job(db, uid, 10, title="old 10", crawled_at=NOW - timedelta(days=5))
    await jr._try_send_reminder_for_user(user)
    assert [j["title"] for j in sent[0]["jobs"]] == ["old 10", "new 9", "old 9"]


@pytest.mark.anyio
async def test_failed_send_does_not_mark_jobs_mailed(env, monkeypatch):
    db, user, sent = env
    uid = str(user["_id"])
    await _job(db, uid, 9)
    await _job(db, uid, 9)

    def boom(**kw):
        raise OSError("smtp down")

    monkeypatch.setattr(jr, "send_apply_reminder_email", boom)
    assert "error" in await jr._try_send_reminder_for_user(user)
    assert await db.jobs.count_documents({f"emailed_{uid}": {"$exists": True}}) == 0


@pytest.mark.anyio
async def test_overlapping_runs_mail_each_job_once(env):
    """Two scheduler runs at once (two processes, e.g. during a PM2 restart):
    only one may send, or the same jobs go out twice."""
    import asyncio

    db, user, sent = env
    uid = str(user["_id"])
    await _job(db, uid, 9)
    await _job(db, uid, 8)
    results = await asyncio.gather(
        jr._try_send_reminder_for_user(user), jr._try_send_reminder_for_user(user)
    )
    assert len(sent) == 1, results
    assert sorted(r.get("skipped") or "sent" for r in results) == [
        "in_progress",
        "sent",
    ]
    u = await db.users.find_one({"_id": user["_id"]})
    assert "reminder_lock_until" not in u  # lock released after the send


@pytest.mark.anyio
async def test_stale_reminder_lock_does_not_block_forever(env):
    db, user, sent = env
    uid = str(user["_id"])
    await _job(db, uid, 9)
    await _job(db, uid, 8)
    await db.users.update_one(  # a crashed run left its lock behind
        {"_id": user["_id"]},
        {"$set": {"reminder_lock_until": NOW - timedelta(minutes=1)}},
    )
    assert (await jr._try_send_reminder_for_user(user))["sent"] is True


# ── notification bell ───────────────────────────────────────────────────────


@pytest.fixture
async def bell(env):
    db, user, _ = env
    app = FastAPI()
    app.include_router(users_routes.router)

    async def current():
        return await db.users.find_one({"_id": user["_id"]})

    app.dependency_overrides[get_current_user] = current
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        yield c, db, str(user["_id"])


@pytest.mark.anyio
async def test_bell_apply_soon_dismiss_and_rearm(bell):
    c, db, uid = bell
    await _job(db, uid, 9)
    n = (await c.get("/users/notifications")).json()
    assert [x["kind"] for x in n["notifications"]] == ["apply_soon"]
    assert n["unseen_count"] == 1

    await c.post("/users/notifications/seen")
    assert (await c.get("/users/notifications")).json()["unseen_count"] == 0

    await c.post("/users/notifications/dismiss", json={"key": "apply_soon"})
    assert (await c.get("/users/notifications")).json()["notifications"] == []

    # a newly rated 8+ job re-arms the dismissed entry
    later = datetime.now(timezone.utc) + timedelta(seconds=5)
    await db.jobs.insert_one(
        {
            "crawled_by": uid,
            "title": "New",
            "ratings": {uid: {"score": 8, "rated_at": later}},
        }
    )
    kinds = [
        x["kind"] for x in (await c.get("/users/notifications")).json()["notifications"]
    ]
    assert kinds == ["apply_soon"]


@pytest.mark.anyio
async def test_bell_stale_followup_named(bell, monkeypatch):
    c, db, uid = bell
    monkeypatch.setattr(settings, "stale_followup_days", 7)
    await db.jobs.insert_one(
        {
            "crawled_by": uid,
            "title": "Backend Dev",
            "company": "Acme",
            f"status_{uid}": "APPLIED",
            f"status_at_{uid}": NOW - timedelta(days=10),
        }
    )
    n = (await c.get("/users/notifications")).json()["notifications"]
    assert n[0]["kind"] == "stale_followup"
    assert "Backend Dev at Acme" in n[0]["message"] and "10d ago" in n[0]["message"]


@pytest.mark.anyio
async def test_bell_dismiss_requires_key(bell):
    c, _, _ = bell
    assert (await c.post("/users/notifications/dismiss", json={})).status_code == 400


@pytest.mark.anyio
async def test_bell_dismiss_accepts_a_list_in_one_write(bell):
    c, db, uid = bell
    r = await c.post(
        "/users/notifications/dismiss",
        json={"keys": ["apply_soon", "stale_followup:x"]},
    )
    assert r.status_code == 200
    user = await db.users.find_one({"_id": ObjectId(uid)})
    assert set(user["dismissed_notifications"]) == {"apply_soon", "stale_followup:x"}
    assert (
        await c.post("/users/notifications/dismiss", json={"keys": []})
    ).status_code == 400
