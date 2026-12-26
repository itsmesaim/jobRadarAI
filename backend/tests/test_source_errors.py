"""A job source that fails must say so: stop calling it, never look like "no jobs"."""

import asyncio
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from config import settings
from deps import get_current_user
from routes import crawler as crawler_routes
from services import ats_boards_crawler, jobsapi_indeed_crawler, jooble_crawler
from services import source_errors as se


# ── classification ───────────────────────────────────────────────────────────
def _status_error(code, body=""):
    req = httpx.Request("GET", "http://x")
    return httpx.HTTPStatusError(
        "boom", request=req, response=httpx.Response(code, text=body, request=req)
    )


@pytest.mark.parametrize(
    "exc,kind",
    [
        (_status_error(429), "rate_limit"),
        (_status_error(429, "You have exceeded the MONTHLY quota"), "quota"),
        (_status_error(402), "quota"),
        (_status_error(401), "auth"),
        (_status_error(403), "auth"),
        (_status_error(503), "network"),
        (httpx.ConnectTimeout("slow"), "network"),
        (RuntimeError("odd"), "network"),
    ],
)
def test_classify(exc, kind):
    assert se.classify_exception(exc) == kind


# ── crawlers stop after the first quota / rate limit ─────────────────────────
@pytest.fixture
async def crawl_user(mongo_db, monkeypatch):
    real_sleep = asyncio.sleep

    async def fast(_):
        await real_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", fast)
    monkeypatch.setattr(settings, "jooble_api_key", "k")
    monkeypatch.setattr(settings, "jobsapi_key", "k")
    user = {
        "_id": ObjectId(),
        "email": "c@example.com",
        "primary_role": "Data Analyst",
        "key_skills": ["SQL", "Power BI", "Excel"],
        "preferred_locations": ["Dublin, Ireland", "Cork, Ireland"],
    }
    await mongo_db.users.insert_one(user)
    return user


def _fake_client(calls, code):
    class Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def _answer(self, *a, **k):
            calls.append(1)
            return httpx.Response(
                code,
                json={"jobs": [], "data": []},
                request=httpx.Request("GET", "http://x"),
            )

        post = get = _answer

    return Client


@pytest.mark.anyio
@pytest.mark.parametrize("code,kind", [(429, "rate_limit"), (402, "quota")])
async def test_jooble_stops_after_one_failing_call(crawl_user, monkeypatch, code, kind):
    calls = []
    monkeypatch.setattr(jooble_crawler.httpx, "AsyncClient", _fake_client(calls, code))
    res = await jooble_crawler.crawl_jobs_for_user_jooble(crawl_user)
    assert len(calls) == 1  # 5 terms x 2 locations would be 10 calls
    assert res["errors"] == [{"source": "jooble", "kind": kind}]
    assert res["found"] == 0


@pytest.mark.anyio
async def test_jobsapi_stops_after_one_failing_call(crawl_user, monkeypatch):
    calls = []
    monkeypatch.setattr(
        jobsapi_indeed_crawler.httpx, "AsyncClient", _fake_client(calls, 429)
    )
    res = await jobsapi_indeed_crawler.crawl_jobs_for_user_jobsapi(crawl_user)
    assert len(calls) == 1
    assert res["errors"] == [{"source": "indeed", "kind": "rate_limit"}]


@pytest.mark.anyio
async def test_network_error_is_reported_once_and_other_terms_still_tried(
    crawl_user, monkeypatch
):
    calls = []

    class Client(_fake_client(calls, 200)):
        async def _answer(self, *a, **k):
            calls.append(1)
            raise httpx.ConnectTimeout("slow")

        post = _answer

    monkeypatch.setattr(jooble_crawler.httpx, "AsyncClient", Client)
    monkeypatch.setattr(settings, "extra_calls_per_source", 8)  # 2 places + 8 extras
    res = await jooble_crawler.crawl_jobs_for_user_jooble(crawl_user)
    assert len(calls) == 10  # transient: keep trying the other terms
    assert res["errors"] == [{"source": "jooble", "kind": "network"}]  # but one entry


@pytest.mark.anyio
async def test_missing_keys_are_errors_and_make_no_calls(crawl_user, monkeypatch):
    calls = []
    monkeypatch.setattr(settings, "jooble_api_key", "")
    monkeypatch.setattr(settings, "jobsapi_key", "")
    monkeypatch.setattr(jooble_crawler.httpx, "AsyncClient", _fake_client(calls, 200))
    monkeypatch.setattr(
        jobsapi_indeed_crawler.httpx, "AsyncClient", _fake_client(calls, 200)
    )
    j = await jooble_crawler.crawl_jobs_for_user_jooble(crawl_user)
    i = await jobsapi_indeed_crawler.crawl_jobs_for_user_jobsapi(crawl_user)
    assert not calls
    assert j["errors"] == [{"source": "jooble", "kind": "missing_key"}]
    assert i["errors"] == [{"source": "indeed", "kind": "missing_key"}]


@pytest.mark.anyio
async def test_healthy_crawl_has_empty_errors(crawl_user, monkeypatch):
    monkeypatch.setattr(jooble_crawler.httpx, "AsyncClient", _fake_client([], 200))
    res = await jooble_crawler.crawl_jobs_for_user_jooble(crawl_user)
    assert res["errors"] == []


# ── summary wording ──────────────────────────────────────────────────────────
def _r(found=0, stored=0, errors=(), boards=None):
    d = {"found": found, "stored": stored, "skipped": 0, "errors": list(errors)}
    if boards is not None:
        d["boards"] = boards
    return d


def test_partial_failure_names_the_source():
    out = se.summarize(
        jooble=_r(3, 2),
        indeed=_r(errors=[{"source": "indeed", "kind": "quota"}]),
        ats=_r(1, 1, boards=2),
    )
    assert not out["all_failed"]
    assert (
        out["message"] == "Searched Jooble and career boards. Indeed is at its limit."
    )
    assert out["errors"] == [{"source": "indeed", "kind": "quota"}]


def test_all_failed_when_every_active_source_errored():
    out = se.summarize(
        jooble=_r(errors=[{"source": "jooble", "kind": "rate_limit"}]),
        indeed=_r(errors=[{"source": "indeed", "kind": "missing_key"}]),
        ats=_r(boards=0),  # no boards configured: not an active source
    )
    assert out["all_failed"]
    assert out["message"] == "We could not search right now. This did not use a search."


def test_missing_key_is_never_shown_to_the_user():
    out = se.summarize(
        jooble=_r(2, 2),
        indeed=_r(errors=[{"source": "indeed", "kind": "missing_key"}]),
        ats=_r(boards=0),
    )
    assert not out["all_failed"] and out["message"] is None and out["errors"] == []


def test_source_that_errored_after_finding_jobs_is_partial_not_failed():
    out = se.summarize(
        jooble=_r(5, 3, errors=[{"source": "jooble", "kind": "network"}]),
        indeed=_r(),
        ats=_r(boards=0),
    )
    assert not out["all_failed"]
    assert "Jooble did not respond" in out["message"]


def test_clean_run_has_no_message():
    out = se.summarize(jooble=_r(1, 1), indeed=_r(1, 1), ats=_r(boards=0))
    assert out["message"] is None and not out["all_failed"]


# ── the search route ─────────────────────────────────────────────────────────
@pytest.fixture
async def client(mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "admin_email", "admin@example.com")
    monkeypatch.setattr(settings, "free_search_limit", 3)
    monkeypatch.setattr(settings, "free_daily_token_limit", 0)
    monkeypatch.setattr(settings, "free_monthly_token_limit", 0)
    alerts = []
    monkeypatch.setattr(se, "send_source_alert_email", lambda **k: alerts.append(k))
    user = {"_id": ObjectId(), "email": "s@example.com", "name": "S"}
    await mongo_db.users.insert_one(user)

    async def current_user():
        return await mongo_db.users.find_one({"_id": user["_id"]})

    app = FastAPI()
    app.include_router(crawler_routes.router)
    app.dependency_overrides[get_current_user] = current_user
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        yield c, mongo_db, user, alerts


def _crawlers(monkeypatch, jooble, indeed, ats):
    for name, res in (
        ("crawl_jobs_for_user_jooble", jooble),
        ("crawl_jobs_for_user_jobsapi", indeed),
        ("crawl_jobs_for_user_ats_boards", ats),
    ):

        async def fake(user, _res=res, **kw):
            return dict(_res)

        monkeypatch.setattr(crawler_routes, name, fake)


async def _searches(db, user):
    doc = await db.users.find_one({"_id": user["_id"]})
    return int((doc.get("usage") or {}).get("searches", 0) or 0)


@pytest.mark.anyio
async def test_all_sources_failed_refunds_the_search(client, monkeypatch):
    c, db, user, _ = client
    _crawlers(
        monkeypatch,
        _r(errors=[{"source": "jooble", "kind": "rate_limit"}]),
        _r(errors=[{"source": "indeed", "kind": "quota"}]),
        _r(boards=0),
    )
    r = await c.post("/crawler/search")
    assert r.status_code == 503
    assert (
        r.json()["detail"]
        == "We could not search right now. This did not use a search."
    )
    assert await _searches(db, user) == 0
    assert (
        await c.post("/crawler/search")
    ).status_code == 503  # lock released, not 409


@pytest.mark.anyio
async def test_partial_failure_returns_message_and_still_counts(client, monkeypatch):
    c, db, user, _ = client
    _crawlers(
        monkeypatch,
        _r(3, 2),
        _r(errors=[{"source": "indeed", "kind": "quota"}]),
        _r(1, 1, boards=2),
    )
    r = await c.post("/crawler/search")
    body = r.json()
    assert r.status_code == 200
    assert (
        body["warning"] == "Searched Jooble and career boards. Indeed is at its limit."
    )
    assert body["source_errors"] == [{"source": "indeed", "kind": "quota"}]
    assert await _searches(db, user) == 1


@pytest.mark.anyio
async def test_missing_key_stays_out_of_the_response(client, monkeypatch):
    c, db, user, _ = client
    _crawlers(
        monkeypatch,
        _r(2, 2),
        _r(errors=[{"source": "indeed", "kind": "missing_key"}]),
        _r(boards=0),
    )
    r = await c.post("/crawler/search")
    assert r.status_code == 200 and "key" not in r.text.lower()
    assert r.json().get("warning") is None


@pytest.mark.anyio
async def test_status_exposes_last_crawl_errors_without_keys(client, monkeypatch):
    c, db, user, _ = client
    await se.record_crawl_status(
        str(user["_id"]),
        errors=[
            {"source": "jooble", "kind": "quota"},
            {"source": "indeed", "kind": "missing_key"},
        ],
        stored=0,
    )
    s = (await c.get("/crawler/status")).json()
    assert s["last_crawl_errors"] == [{"source": "jooble", "kind": "quota"}]
    assert s["last_crawl_message"] == "Jooble is at its limit."
    doc = await db.users.find_one({"_id": user["_id"]})
    assert len(doc["crawl_status"]["errors"]) == 2  # the full list is kept for the logs


def test_summary_marks_partial_when_some_source_still_worked():
    bad = {"errors": [{"source": "jooble", "kind": "quota"}], "found": 0, "stored": 0}
    good = {"errors": [], "found": 12, "stored": 3}
    part = se.summarize(jooble=bad, indeed=good, ats={"boards": 0})
    assert part["partial"] is True and part["all_failed"] is False
    dead = se.summarize(jooble=bad, indeed=dict(bad), ats={"boards": 0})
    assert dead["partial"] is False and dead["all_failed"] is True
    clean = se.summarize(jooble=good, indeed=good, ats={"boards": 0})
    assert clean["partial"] is False


@pytest.mark.anyio
async def test_status_exposes_partial_flag(client):
    c, db, user, _ = client
    await se.record_crawl_status(
        str(user["_id"]),
        errors=[{"source": "jooble", "kind": "quota"}],
        stored=4,
        partial=True,
    )
    assert (await c.get("/crawler/status")).json()["last_crawl_partial"] is True
    await se.record_crawl_status(
        str(user["_id"]), errors=[{"source": "jooble", "kind": "quota"}], stored=0
    )
    assert (await c.get("/crawler/status")).json()["last_crawl_partial"] is False


# ── admin alerts ─────────────────────────────────────────────────────────────
@pytest.mark.anyio
async def test_alerts_only_quota_and_auth_once_per_source_per_day(
    mongo_db, monkeypatch
):
    sent = []
    monkeypatch.setattr(se, "send_source_alert_email", lambda **k: sent.append(k))
    monkeypatch.setattr(settings, "admin_email", "admin@example.com")

    await se.alert_admin([{"source": "jooble", "kind": "rate_limit"}])
    await se.alert_admin([{"source": "jooble", "kind": "network"}])
    await se.alert_admin([{"source": "jooble", "kind": "missing_key"}])
    assert sent == []

    await se.alert_admin([{"source": "jooble", "kind": "quota"}])
    await se.alert_admin([{"source": "jooble", "kind": "quota"}])
    await se.alert_admin(
        [{"source": "jooble", "kind": "auth"}]
    )  # same source, same day
    assert len(sent) == 1 and sent[0]["source"] == "jooble"

    await se.alert_admin([{"source": "indeed", "kind": "auth"}])
    assert len(sent) == 2

    # next day: allowed again
    monkeypatch.setattr(se, "_today", lambda: "2099-01-01")
    await se.alert_admin([{"source": "jooble", "kind": "quota"}])
    assert len(sent) == 3


@pytest.mark.anyio
async def test_a_failing_email_never_breaks_the_search(mongo_db, monkeypatch):
    def boom(**k):
        raise RuntimeError("smtp down")

    monkeypatch.setattr(se, "send_source_alert_email", boom)
    monkeypatch.setattr(settings, "admin_email", "admin@example.com")
    await se.alert_admin([{"source": "jooble", "kind": "quota"}])  # must not raise
