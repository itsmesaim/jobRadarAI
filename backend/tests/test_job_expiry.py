"""Phase 6: closing dates, liveness check, closed jobs kept out of reminders,
the apply-soon bell and the dashboard Active view."""

from datetime import datetime, timedelta, timezone

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from deps import get_current_user
from routes import crawler as crawler_routes
from routes import jobs as jobs_routes
from services import job_age, url_fetch
from services import job_reminders as jr
from services.job_age import is_open, parse_closing_date
from services.job_dedup import insert_job_if_new

NOW = datetime.now(timezone.utc)


def _d(y, m, d):
    return datetime(y, m, d, 23, 59, 59, tzinfo=timezone.utc)


# ── 1. closing-date parser ──────────────────────────────────────────────────


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Closing date: 15 Dec 2026", _d(2026, 12, 15)),
        ("Closing Date - 15th December 2026. Apply now", _d(2026, 12, 15)),
        ("Apply by 3 January 2027", _d(2027, 1, 3)),
        ("Deadline: 2026-12-20", _d(2026, 12, 20)),
        ("Application deadline: December 20, 2026", _d(2026, 12, 20)),
        ("Applications close on 20/12/2026", _d(2026, 12, 20)),
        ("Applications close: 05/01/2027", _d(2027, 1, 5)),  # day first (UK/EU)
        (
            '{"@type": "JobPosting", "validThrough": "2026-12-31T00:00:00Z"}',
            datetime(2026, 12, 31, tzinfo=timezone.utc),
        ),
        ("Great team, apply today", None),
        ("We closed a 15 Dec 2026 funding round", None),  # date without a closing cue
        ("Closing date: 31 Feb 2026", None),  # invalid date
    ],
)
def test_parse_closing_date(text, expected):
    assert parse_closing_date(text) == expected


def test_parse_closing_date_takes_first_cue_only_in_first_part_of_text():
    assert parse_closing_date("x " * 5000 + "Closing date: 15 Dec 2026") is None


# ── is_open (shared predicate) ──────────────────────────────────────────────


def test_is_open():
    uid = "u1"
    assert is_open({"posted_at": NOW.isoformat()}, uid)
    assert not is_open({f"closed_{uid}_at": NOW}, uid)
    assert is_open({"closed_other_at": NOW}, uid)  # another user's check
    assert not is_open({"closes_at": NOW - timedelta(days=1)}, uid)
    assert is_open({"closes_at": NOW + timedelta(days=1)}, uid)
    assert not is_open({"posted_at": (NOW - timedelta(days=60)).isoformat()}, uid)


# ── closes_at stored at crawl and on manual JD ─────────────────────────────


@pytest.mark.anyio
async def test_crawl_insert_stores_closes_at(mongo_db):
    doc = {
        "crawled_by": "u1",
        "url_hash": "h1",
        "content_fingerprint": "f1",
        "title": "Dev",
        "company": "Acme",
        "full_text": "Closing date: 15 Dec 2026",
    }
    assert await insert_job_if_new(mongo_db, doc)
    stored = await mongo_db.jobs.find_one({"url_hash": "h1"})
    assert stored["closes_at"].replace(tzinfo=timezone.utc) == _d(2026, 12, 15)


@pytest.mark.anyio
async def test_crawl_insert_without_date_has_no_closes_at(mongo_db):
    doc = {
        "crawled_by": "u1",
        "url_hash": "h2",
        "content_fingerprint": "f2",
        "title": "Dev",
        "company": "Acme",
        "full_text": "no date",
    }
    await insert_job_if_new(mongo_db, doc)
    assert "closes_at" not in await mongo_db.jobs.find_one({"url_hash": "h2"})


@pytest.fixture
async def api(mongo_db, monkeypatch):
    me = {"_id": ObjectId(), "email": "tester@example.com"}

    async def no_quota(user, operation):
        return False, "limit", ""

    monkeypatch.setattr("services.limits.reserve_credits", no_quota)
    app = FastAPI()
    app.include_router(jobs_routes.router)
    app.dependency_overrides[get_current_user] = lambda: me
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        yield c, me, mongo_db


@pytest.mark.anyio
async def test_manual_jd_stores_closes_at(api):
    c, me, db = api
    r = await c.post(
        "/jobs/manual",
        json={
            "title": "Dev",
            "company": "Acme",
            "url": "https://jobs.example.com/1",
            "jd_text": "Build APIs in Python. " * 10 + "Apply by 3 January 2027",
        },
    )
    assert r.status_code == 200, r.text
    doc = await db.jobs.find_one({"_id": ObjectId(r.json()["id"])})
    assert doc["closes_at"].replace(tzinfo=timezone.utc) == _d(2027, 1, 3)


# ── 2. API exposes closes_at / closed for the JobCard badge ────────────────


def test_format_job_exposes_closing_fields():
    uid = "u1"
    job = {"_id": ObjectId(), "closes_at": _d(2026, 12, 15), f"closed_{uid}_at": NOW}
    out = jobs_routes._format_job(job, uid)
    assert out["closes_at"] == _d(2026, 12, 15) and out["listing_closed"] is True
    assert jobs_routes._format_job({"_id": ObjectId()}, uid)["listing_closed"] is False


# ── 3. liveness check ───────────────────────────────────────────────────────


@pytest.fixture
def public_dns(monkeypatch):
    import ipaddress

    monkeypatch.setattr(
        url_fetch,
        "_resolve_host_ips",
        lambda h: [ipaddress.ip_address("93.184.216.34")],
    )


def _client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.mark.anyio
@pytest.mark.parametrize(
    "status,body,expected",
    [
        (404, "", "closed"),
        (410, "", "closed"),
        (200, "<html>Sorry, this job is no longer available.</html>", "closed"),
        (200, "<html>Senior Python Engineer. Apply now.</html>", "open"),
        (500, "", "unknown"),
        (403, "", "unknown"),  # bot-blocked boards: can't tell
        # the phrase is only in script, style or a comment: the visible page is a live job
        (
            200,
            "<html><body><h1>Python Engineer</h1><script>const e='page not found';"
            "const j='no longer available'</script></body></html>",
            "open",
        ),
        (
            200,
            "<html><style>.x::after{content:'job not found'}</style>"
            "<!-- no longer available --><p>Apply now</p></html>",
            "open",
        ),
        (200, "<html><body><h1>Page not found</h1></body></html>", "closed"),
        (200, "<html><title>Job not found</title></html>", "closed"),
    ],
)
async def test_check_listing(public_dns, status, body, expected):
    async with _client(lambda req: httpx.Response(status, text=body)) as client:
        assert (
            await job_age.check_listing("https://jobs.example.com/1", client=client)
            == expected
        )


@pytest.mark.anyio
async def test_check_listing_network_error_is_unknown(public_dns):
    def boom(req):
        raise httpx.ConnectError("down")

    async with _client(boom) as client:
        assert (
            await job_age.check_listing("https://jobs.example.com/1", client=client)
            == "unknown"
        )


@pytest.mark.anyio
async def test_check_listing_blocks_internal_urls():
    assert await job_age.check_listing("http://127.0.0.1/admin") == "unknown"
    assert await job_age.check_listing("") == "unknown"


@pytest.mark.anyio
async def test_listing_status_route_stores_closed_flag(api, public_dns, monkeypatch):
    c, me, db = api
    uid = str(me["_id"])
    res = await db.jobs.insert_one(
        {"crawled_by": uid, "url": "https://jobs.example.com/1"}
    )

    async def closed(url, **kw):
        return "closed"

    monkeypatch.setattr(jobs_routes, "check_listing", closed)
    r = await c.get(f"/jobs/{res.inserted_id}/listing-status")
    assert r.json() == {"status": "closed"}
    assert (await db.jobs.find_one({"_id": res.inserted_id})).get(f"closed_{uid}_at")


@pytest.mark.anyio
async def test_listing_status_route_is_owner_only(api):
    c, _, db = api
    res = await db.jobs.insert_one(
        {"crawled_by": str(ObjectId()), "url": "https://x.example.com"}
    )
    assert (await c.get(f"/jobs/{res.inserted_id}/listing-status")).status_code == 404


# ── 4. closed jobs excluded from reminders, bell, Active view ──────────────


async def _hot(db, uid, **extra):
    res = await db.jobs.insert_one(
        {
            "crawled_by": uid,
            "title": "Job",
            "url": "https://jobs.example.com/x",
            "ratings": {uid: {"score": 9, "rated_at": NOW}},
            **extra,
        }
    )
    return res.inserted_id


@pytest.mark.anyio
async def test_reminder_and_bell_skip_closed_and_past_jobs(mongo_db):
    uid = str(ObjectId())
    live = await _hot(mongo_db, uid, closes_at=NOW + timedelta(days=3))
    await _hot(mongo_db, uid, closes_at=NOW - timedelta(days=1))
    await _hot(mongo_db, uid, **{f"closed_{uid}_at": NOW})
    await _hot(mongo_db, uid, posted_at=(NOW - timedelta(days=60)).isoformat())
    got = await jr.get_high_score_unapplied_jobs(uid, min_score=8)
    assert [j["id"] for j in got] == [str(live)]
    assert await jr.count_high_score_unapplied_jobs(uid, min_score=8) == 1
    assert await crawler_routes.get_apply_soon_count(mongo_db, uid) == 1


@pytest.mark.anyio
async def test_reopened_job_past_its_closing_date_still_counts_as_apply_soon(mongo_db):
    """'Still open' on a job whose closing date passed must put it back in the counts."""
    uid = str(ObjectId())
    await _hot(
        mongo_db,
        uid,
        closes_at=NOW - timedelta(days=2),
        **{f"reopened_{uid}_at": NOW},
    )
    assert await jr.count_high_score_unapplied_jobs(uid, min_score=8) == 1
    assert await crawler_routes.get_apply_soon_count(mongo_db, uid) == 1
    assert len(await jr.get_high_score_unapplied_jobs(uid, min_score=8)) == 1


def test_active_view_query_excludes_closed_and_past():
    uid = "u1"
    active = jobs_routes._build_list_query(
        uid,
        score_min=0,
        score_max=10,
        rating="all",
        status=None,
        source=None,
        q=None,
        exclude_terminal=True,
    )
    every = jobs_routes._build_list_query(
        uid,
        score_min=0,
        score_max=10,
        rating="all",
        status=None,
        source=None,
        q=None,
        exclude_terminal=False,
    )
    assert f"closed_{uid}_at" in str(active) and "closes_at" in str(active)
    assert f"closed_{uid}_at" not in str(every) and "closes_at" not in str(every)


@pytest.mark.anyio
async def test_active_view_lists_only_open_jobs(api):
    c, me, db = api
    uid = str(me["_id"])
    for i, extra in enumerate(
        (
            {},
            {"closes_at": NOW - timedelta(days=1)},
            {f"closed_{uid}_at": NOW},
            {"closes_at": NOW + timedelta(days=2)},
        )
    ):
        await db.jobs.insert_one(
            {
                "crawled_by": uid,
                "title": f"Job {i}",
                "company": f"Co {i}",
                "ratings": {},
                **extra,
            }
        )
    active = (
        await c.get(
            "/jobs",
            params={
                "exclude_terminal": "true",
                "rating": "all",
                "score_min": 0,
                "score_max": 10,
            },
        )
    ).json()
    every = (
        await c.get("/jobs", params={"rating": "all", "score_min": 0, "score_max": 10})
    ).json()
    assert active["total"] == 2 and every["total"] == 4


# ── 5. expiry never hides what the user touched; undo; failed checks never expire ─────


async def _mk(db, uid, title, **extra):
    res = await db.jobs.insert_one(
        {
            "crawled_by": uid,
            "title": title,
            "company": f"Co {title}",
            "ratings": {},
            **extra,
        }
    )
    return res.inserted_id


async def _titles(c, **params):
    r = await c.get(
        "/jobs", params={"rating": "all", "score_min": 0, "score_max": 10, **params}
    )
    return {j["title"]: j for j in r.json()["jobs"]}


@pytest.mark.anyio
async def test_saved_and_chatted_jobs_stay_visible_with_closed_flag_but_untouched_closed_ones_hide(
    api,
):
    c, me, db = api
    uid = str(me["_id"])
    closed = {f"closed_{uid}_at": NOW}
    await _mk(db, uid, "open untouched")
    await _mk(db, uid, "closed untouched", **closed)
    await _mk(db, uid, "closed saved", **closed, **{f"status_{uid}": "SAVED"})
    await _mk(
        db,
        uid,
        "expired chatted",
        closes_at=NOW - timedelta(days=2),
        job_threads={uid: [{"role": "user", "content": "is this role remote?"}]},
    )
    await _mk(
        db, uid, "closed interviewing", **closed, **{f"status_{uid}": "INTERVIEWING"}
    )
    got = await _titles(c, exclude_terminal="true")
    assert set(got) == {
        "open untouched",
        "closed saved",
        "expired chatted",
        "closed interviewing",
    }
    assert (
        got["closed saved"]["listing_closed"] is True
    )  # the card shows its "Closed" label
    assert (
        got["expired chatted"]["closes_at"] is not None
    )  # past date: badge reads "Closed"
    assert "closed untouched" not in got


@pytest.mark.anyio
async def test_applied_jobs_that_closed_are_still_listed_in_all_and_on_the_board(api):
    c, me, db = api
    uid = str(me["_id"])
    await _mk(
        db,
        uid,
        "closed applied",
        **{f"closed_{uid}_at": NOW, f"status_{uid}": "APPLIED"},
    )
    await _mk(
        db,
        uid,
        "expired offer",
        closes_at=NOW - timedelta(days=9),
        **{f"status_{uid}": "OFFER"},
    )
    every = await _titles(c)
    assert {"closed applied", "expired offer"} <= set(every) and every[
        "closed applied"
    ]["listing_closed"] is True
    board = await c.get(
        "/jobs",
        params={"kanban": "true", "rating": "all", "score_min": 0, "score_max": 10},
    )
    assert "closed applied" in board.text and "expired offer" in board.text


@pytest.mark.anyio
async def test_still_open_undo_brings_a_wrongly_closed_job_back(api):
    c, me, db = api
    uid = str(me["_id"])
    jid = await _mk(db, uid, "wrongly closed", **{f"closed_{uid}_at": NOW})
    expired = await _mk(db, uid, "date passed", closes_at=NOW - timedelta(days=3))
    assert set(await _titles(c, exclude_terminal="true")) == set()
    for j in (jid, expired):
        r = await c.post(f"/jobs/{j}/still-open")
        assert r.status_code == 200 and r.json() == {"status": "open"}
    got = await _titles(c, exclude_terminal="true")
    assert set(got) == {"wrongly closed", "date passed"}
    assert (
        got["wrongly closed"]["listing_closed"] is False
        and got["date passed"]["closes_at"] is None
    )
    doc = await db.jobs.find_one({"_id": jid})
    assert f"closed_{uid}_at" not in doc and doc[f"reopened_{uid}_at"]
    assert is_open(
        await db.jobs.find_one({"_id": expired}), uid
    )  # reminders and the bell see it again


@pytest.mark.anyio
async def test_still_open_is_owner_only_and_rejects_bad_ids(api):
    c, me, db = api
    other = await _mk(db, str(ObjectId()), "someone elses")
    assert (await c.post(f"/jobs/{other}/still-open")).status_code == 404
    assert (await c.post("/jobs/not-an-id/still-open")).status_code == 404
    assert f"reopened_{me['_id']}_at" not in await db.jobs.find_one({"_id": other})


@pytest.mark.anyio
@pytest.mark.parametrize("verdict", ["unknown", "open"])
async def test_a_liveness_check_that_cannot_tell_never_closes_a_job(
    api, monkeypatch, verdict
):
    c, me, db = api
    uid = str(me["_id"])
    jid = await _mk(db, uid, "maybe", url="https://jobs.example.com/9")

    async def check(url, **kw):
        return verdict

    monkeypatch.setattr(jobs_routes, "check_listing", check)
    await c.get(f"/jobs/{jid}/listing-status")
    assert f"closed_{uid}_at" not in await db.jobs.find_one({"_id": jid})
    assert "maybe" in await _titles(c, exclude_terminal="true")


@pytest.mark.anyio
async def test_manual_job_keeps_title_and_company_in_their_own_fields(api):
    """Customer run: the company was glued onto the title and the company field was empty,
    so the letter said 'at your company' and the list showed no company."""
    c, me, db = api
    r = await c.post(
        "/jobs/manual",
        json={
            "title": "Backend Developer",
            "company": "Northwind Billing",
            "jd_text": "Build APIs in Python. " * 10,
        },
    )
    assert r.status_code == 200, r.text
    doc = await db.jobs.find_one({"_id": ObjectId(r.json()["id"])})
    assert doc["title"] == "Backend Developer"
    assert doc["company"] == "Northwind Billing"
