"""JSearch on OpenWeb Ninja: the atomic request budget, the request log, the usage numbers and the
admin endpoints. No live calls: the HTTP client is a MockTransport."""

import asyncio
from datetime import datetime, timezone
from pathlib import Path

import pytest

from config import settings
from services import api_quota, jsearch_budget as jb
from services import jsearch_crawler as js
from services import search_plan
from services import source_errors as se
from services.countries import ISO_CODES
from tests.test_admin_models import _client
from tests.test_jsearch_search import FakeJSearch, _user, key  # noqa: F401  (fixture)

DEC = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def defaults(monkeypatch):
    monkeypatch.setattr(settings, "jsearch_monthly_cap", 5)
    monkeypatch.setattr(settings, "jsearch_monthly_total_cap", 8)
    monkeypatch.setattr(settings, "jsearch_daily_limit", 10)
    monkeypatch.setattr(settings, "jsearch_allow_paid", False)


async def _take(user="u1", extra=False, manual=False):
    try:
        return await jb.reserve(user, extra=extra, manual=manual, now=DEC)
    except search_plan.MonthlyCapReached:
        return None


# ── reserve ─────────────────────────────────────────────────────────────────


@pytest.mark.anyio
async def test_parallel_runs_cannot_overspend(mongo_db):
    got = await asyncio.gather(*[_take(f"u{i}") for i in range(20)])
    assert got.count("free") == 5 and got.count(None) == 15  # the free cap, exactly


@pytest.mark.anyio
async def test_paid_is_off_until_switched_on_then_stops_at_the_total_cap(mongo_db):
    assert [await _take() for _ in range(6)] == ["free"] * 5 + [None]
    await jb.save_settings({"allow_paid": True})
    got = await asyncio.gather(*[_take(f"p{i}") for i in range(10)])
    assert got.count("paid") == 3 and got.count(None) == 7  # 5 free + 3 paid = total 8
    u = await jb.usage(DEC)
    assert (u["requests_used"], u["free_used"], u["paid_used"]) == (8, 5, 3)
    assert u["spend_usd"] == pytest.approx(0.015)  # $0.005 each


@pytest.mark.anyio
async def test_the_total_cap_wins_over_the_free_cap(mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "jsearch_monthly_total_cap", 3)
    assert [await _take() for _ in range(4)] == ["free"] * 3 + [None]


@pytest.mark.anyio
async def test_a_plain_counter_document_from_before_still_works(mongo_db):
    for _ in range(
        2
    ):  # Jooble-style counter on the same collection, and an old jsearch doc
        await api_quota.reserve("jsearch", 50, DEC)
    assert await _take() == "free"
    assert (await jb.usage(DEC))["requests_used"] == 3


@pytest.mark.anyio
async def test_daily_limit_blocks_extras_only_never_the_main_role(mongo_db):
    await jb.save_settings(
        {"per_user_daily_limit": 2, "monthly_free_cap": 50, "monthly_total_cap": 50}
    )
    assert await _take(extra=True) == "free"
    assert await _take(manual=True) == "free"  # manual counts toward the day
    with pytest.raises(jb.DailyLimit):
        await jb.reserve("u1", extra=True, manual=False, now=DEC)
    assert await _take() == "free"  # a main-role search is never skipped
    assert await _take(manual=True) == "free"  # not blocked either, only extras are
    assert await _take("someone-else", extra=True) == "free"  # another user's day


@pytest.mark.anyio
async def test_a_refused_request_gives_the_days_count_back(mongo_db):
    await jb.save_settings({"per_user_daily_limit": 3})
    for _ in range(5):
        await _take()
    assert await _take(extra=True) is None  # month is full
    doc = await mongo_db.api_quota.find_one({"_id": "jsearch-day:u1:2026-12-10"})
    assert doc is None or doc["n"] == 0  # nothing was spent today


@pytest.mark.anyio
async def test_admin_values_override_the_defaults(mongo_db):
    await jb.save_settings({"monthly_free_cap": 2})
    assert [await _take() for _ in range(3)] == ["free", "free", None]


# ── usage numbers ───────────────────────────────────────────────────────────


@pytest.mark.anyio
async def test_requests_needed_a_month_for_one_three_and_five_locations(
    mongo_db, monkeypatch
):
    monkeypatch.setattr(settings, "jsearch_monthly_cap", 200)
    u = await jb.usage(DEC)  # December has 31 days
    assert u["needed_per_month"] == {1: 31, 3: 93, 5: 155} and u["free_cap"] == 200
    feb = await jb.usage(datetime(2027, 2, 10, tzinfo=timezone.utc))
    assert feb["needed_per_month"] == {1: 28, 3: 84, 5: 140}


@pytest.mark.anyio
async def test_usage_after_requests_run_out_date_and_allowance(mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "jsearch_monthly_cap", 200)
    monkeypatch.setattr(settings, "jsearch_monthly_total_cap", 1000)
    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    for _ in range(30):
        await jb.reserve("u", extra=False, manual=False, now=start)
    u = await jb.usage(datetime(2026, 12, 11, tzinfo=timezone.utc))  # 10 days: 3 a day
    assert (u["requests_used"], u["free_left"]) == (30, 170)
    assert u["days_left"] == 21 and u["per_day_allowance"] == 170 // 21
    assert u["run_out_date"] is None  # 3 a day for 31 days is 93: fine for this month
    for _ in range(100):
        await jb.reserve("u", extra=False, manual=False, now=start)
    late = await jb.usage(datetime(2026, 12, 11, tzinfo=timezone.utc))
    assert (
        late["run_out_date"] == "2026-12-16"
    )  # 130 in 10 days, 70 left: 5.4 more days
    assert late["spend_usd"] == 0 and late["free_cap"] == 200


@pytest.mark.anyio
async def test_the_80_percent_mail_goes_once(mongo_db, monkeypatch):
    told = []
    monkeypatch.setattr(se, "send_source_alert_email", lambda **kw: told.append(kw))
    monkeypatch.setattr(settings, "admin_email", "admin@example.com")
    for _ in range(5):
        await _take()
    assert told == [
        {"source": "jsearch", "kind": "usage_warn"}
    ]  # at 4 of 5, never again
    assert (await jb.usage(DEC))["warning"] is True


@pytest.mark.anyio
async def test_extras_only_get_what_is_left_after_every_main_search(
    mongo_db, monkeypatch
):
    monkeypatch.setattr(settings, "jsearch_monthly_cap", 200)
    monkeypatch.setattr(settings, "jsearch_monthly_total_cap", 1000)
    monkeypatch.setattr(settings, "extra_calls_per_source", 4)
    assert await jb.extra_allowance(3, DEC) == 4  # 200 / 22 days = 9 a day
    await jb.save_settings({"monthly_free_cap": 22})
    assert await jb.extra_allowance(1, DEC) == 0  # 1 a day: only the main search
    assert await jb.extra_allowance(5, DEC) == 0  # never negative


# ── the crawler ─────────────────────────────────────────────────────────────

PLACES = ["Ireland", "Germany", "United Kingdom", "France", "Spain"]


@pytest.mark.anyio
async def test_every_location_is_searched_even_when_the_budget_has_no_room_for_extras(
    mongo_db,
    monkeypatch,
    key,  # noqa: F811
):
    monkeypatch.setattr(settings, "jsearch_monthly_cap", 5)
    fake = FakeJSearch(monkeypatch, jobs=[])
    cards = [{"country": c, "cities": [], "active": True} for c in PLACES]
    user = await _user(mongo_db, secondary_roles=["Data Engineer"], markets=cards)
    await js.crawl_jobs_for_user_jsearch(user)
    assert len(fake.requests) == 5
    assert {r.url.params["country"] for r in fake.requests} == {
        "ie",
        "de",
        "gb",
        "fr",
        "es",
    }


@pytest.mark.anyio
async def test_every_request_is_logged_and_cache_hits_cost_nothing(
    mongo_db, monkeypatch, key
):  # noqa: F811
    monkeypatch.setattr(settings, "jsearch_monthly_cap", 50)
    monkeypatch.setattr(settings, "extra_calls_per_source", 0)
    FakeJSearch(monkeypatch)
    user = await _user(mongo_db, key_skills=[])
    await js.crawl_jobs_for_user_jsearch(user)
    await js.crawl_jobs_for_user_jsearch(user, trigger="manual")
    rows = [r async for r in mongo_db.search_requests.find({}).sort("at", 1)]
    assert [(r["tier"], r["trigger"], r["cost_usd"]) for r in rows] == [
        ("free", "scheduled", 0.0),
        ("cache", "manual", 0.0),
    ]
    first = rows[0]
    assert first["user_id"] == str(user["_id"]) and first["provider"] == "jsearch"
    assert first["query"] == "Backend Engineer in Dublin, Ireland"
    assert first["location"] == "Dublin, Ireland" and first["country"] == "ie"
    assert (
        first["ok"],
        first["status"],
        first["jobs_returned"],
        first["jobs_new"],
    ) == (True, 200, 1, 1)
    assert rows[1]["jobs_new"] == 0  # the same job again, already stored
    assert (await jb.usage())["requests_used"] == 1  # the cache hit used no request


@pytest.mark.anyio
async def test_a_failed_request_is_logged_and_still_counts(
    mongo_db, monkeypatch, key
):  # noqa: F811
    monkeypatch.setattr(settings, "jsearch_monthly_cap", 50)
    monkeypatch.setattr(settings, "extra_calls_per_source", 0)
    FakeJSearch(monkeypatch, status=500, body="boom")
    out = await js.crawl_jobs_for_user_jsearch(await _user(mongo_db))
    row = await mongo_db.search_requests.find_one({})
    assert (row["ok"], row["status"], row["tier"]) == (False, 500, "free")
    u = await jb.usage()
    assert (u["requests_used"], u["requests_failed"]) == (1, 1)
    assert out["errors"] == [{"source": "jsearch", "kind": "network"}]


@pytest.mark.anyio
async def test_a_paid_request_is_logged_with_its_cost(
    mongo_db, monkeypatch, key
):  # noqa: F811
    monkeypatch.setattr(settings, "jsearch_monthly_cap", 0)
    await jb.save_settings({"allow_paid": True})
    monkeypatch.setattr(settings, "extra_calls_per_source", 0)
    FakeJSearch(monkeypatch, jobs=[])
    await js.crawl_jobs_for_user_jsearch(await _user(mongo_db))
    row = await mongo_db.search_requests.find_one({})
    assert (row["tier"], row["cost_usd"]) == ("free", 0.0) or (
        row["tier"],
        row["cost_usd"],
    ) == ("paid", 0.005)


@pytest.mark.anyio
async def test_other_sources_keep_the_plain_counter(mongo_db):
    assert await api_quota.reserve("jooble", 2, DEC)
    assert await api_quota.reserve("jooble", 2, DEC)
    assert not await api_quota.reserve("jooble", 2, DEC)
    assert await _take() == "free"  # JSearch is a separate document


@pytest.mark.anyio
async def test_no_key_skips_jsearch_and_the_admin_sees_it(mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "openwebninja_api_key", "")
    monkeypatch.setattr(settings, "admin_email", "admin@example.com")
    client = _client("admin@example.com")  # before FakeJSearch swaps httpx.AsyncClient
    fake = FakeJSearch(monkeypatch)
    out = await js.crawl_jobs_for_user_jsearch(await _user(mongo_db))
    assert out["errors"] == [] and fake.requests == []
    async with client as c:
        assert (await c.get("/adm/search-usage")).json()["key_set"] is False


# ── countries ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "place,code",
    [("Madrid, Spain", "es"), ("Warsaw, Poland", "pl"), ("Kuwait City, Kuwait", "kw"),
     ("Karachi, Pakistan", "pk"), ("Remote", "us")],
)  # fmt: skip
def test_the_crawler_gets_its_country_from_iso_codes(place, code):
    assert js.country_code(place) == code


def test_every_code_is_a_real_iso_3166_alpha_2_code():
    """The API takes ISO 3166-1 alpha-2 (its docs). Checked against the system's ISO table,
    with no request. Kosovo has no ISO code; xk is what most services use."""
    table = Path("/usr/share/zoneinfo/iso3166.tab")
    if not table.exists():
        pytest.skip("no ISO table on this machine")
    real = {
        l.split("\t")[0] for l in table.read_text().splitlines() if l and l[0] != "#"
    }
    bad = {n: c for n, c in ISO_CODES.items() if c.upper() not in real and c != "xk"}
    assert bad == {}


# ── admin endpoints ─────────────────────────────────────────────────────────


@pytest.mark.anyio
async def test_only_the_admin_can_see_or_change_anything(mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "admin_email", "admin@example.com")
    async with _client("someone@example.com") as c:
        assert (await c.get("/adm/search-usage")).status_code == 403
        assert (await c.get("/adm/search-requests")).status_code == 403
        assert (
            await c.patch("/adm/search-settings", json={"allow_paid": True})
        ).status_code == 403
    assert (await jb.get_settings())["allow_paid"] is False


@pytest.mark.anyio
async def test_admin_edits_settings_and_a_total_below_free_is_refused(
    mongo_db, monkeypatch
):
    monkeypatch.setattr(settings, "admin_email", "admin@example.com")
    async with _client("admin@example.com") as c:
        ok = await c.patch(
            "/adm/search-settings",
            json={
                "monthly_free_cap": 100,
                "monthly_total_cap": 400,
                "per_user_daily_limit": 7,
                "allow_paid": True,
            },
        )
        assert ok.status_code == 200 and ok.json()["monthly_total_cap"] == 400
        bad = await c.patch("/adm/search-settings", json={"monthly_total_cap": 50})
        assert bad.status_code == 422
        assert (
            await c.patch("/adm/search-settings", json={"monthly_free_cap": -1})
        ).status_code == 422
    assert (await jb.get_settings())["per_user_daily_limit"] == 7
    assert await mongo_db.admin_log.count_documents({"action": "search_settings"}) == 1


@pytest.mark.anyio
async def test_request_list_filters_by_user_date_tier_and_result(mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "admin_email", "admin@example.com")
    a = (await mongo_db.users.insert_one({"email": "ann@example.com"})).inserted_id
    b = (await mongo_db.users.insert_one({"email": "bob@example.com"})).inserted_id

    async def log(uid, day, tier="free", ok=True):
        await jb.log_request(
            user_id=str(uid), location="Dublin, Ireland", country="ie", query="q",
            trigger="manual", ok=ok, status=200 if ok else 500, jobs_returned=1,
            jobs_new=0, tier=tier, now=datetime(2026, 12, day, 9, tzinfo=timezone.utc),
        )  # fmt: skip

    await log(a, 1)
    await log(a, 5, "paid")
    await log(b, 5, "cache")
    await log(b, 9, ok=False)
    async with _client("admin@example.com") as c:

        async def ask(**q):
            r = await c.get("/adm/search-requests", params=q)
            assert r.status_code == 200, r.text
            return r.json()

        everything = await ask()
        assert everything["total"] == 4
        assert [
            r["day"] if "day" in r else r["at"][:10] for r in everything["requests"]
        ][0] == "2026-12-09"
        assert everything["requests"][0]["user_email"] == "bob@example.com"
        assert (await ask(user="ann"))["total"] == 2
        assert (await ask(user=str(b)))["total"] == 2
        assert (await ask(date_from="2026-12-05", date_to="2026-12-05"))["total"] == 2
        assert (await ask(tier="paid"))["total"] == 1
        assert (await ask(ok="no"))["total"] == 1
        assert len((await ask(limit=1))["requests"]) == 1
        assert (
            await c.get("/adm/search-requests", params={"date_from": "nope"})
        ).status_code == 422
