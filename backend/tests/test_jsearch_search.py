"""How a search is built from the user's CV and preferences, and how JSearch jobs are pulled.

No real HTTP: httpx is given a MockTransport. Covers search terms from role / skills / CV, the
location and country sent to JSearch, the per-run call cap, the shared cache, quota and auth
errors, the skip rules, the storage cap, and how the source shows up in the search summary.
"""

from datetime import datetime, timedelta, timezone

import httpx
import pytest

from config import settings
from services import jsearch_crawler as js
from services import job_match as indeed
from services import source_errors as se

PY_JD = "We build Python and FastAPI services for logistics customers in Dublin. " * 5


def _job(n=1, **over):
    base = {
        "job_id": f"j{n}",
        "job_title": f"Backend Engineer {n}",
        "employer_name": f"Company {n}",
        "job_description": PY_JD,
        "job_apply_link": f"https://example.com/jobs/{n}",
        "job_city": "Dublin",
        "job_country": "IE",
        "job_posted_at_datetime_utc": datetime.now(timezone.utc).isoformat(),
    }
    base.update(over)
    return base


class FakeJSearch:
    """Install a MockTransport behind every httpx.AsyncClient the crawler creates."""

    def __init__(self, monkeypatch, jobs=None, status=200, body=""):
        self.requests: list[httpx.Request] = []
        self.jobs = [_job()] if jobs is None else jobs
        self.status, self.body = status, body
        real = httpx.AsyncClient

        def handler(request):
            self.requests.append(request)
            if self.status != 200:
                return httpx.Response(self.status, text=self.body)
            return httpx.Response(
                200, json={"status": "OK", "data": {"jobs": self.jobs, "cursor": "c"}}
            )

        monkeypatch.setattr(
            js.httpx,
            "AsyncClient",
            lambda **kw: real(transport=httpx.MockTransport(handler)),
        )

    def queries(self):
        return [r.url.params["query"] for r in self.requests]


@pytest.fixture
def key(monkeypatch):
    monkeypatch.setattr(settings, "openwebninja_api_key", "test-key-not-real")
    monkeypatch.setattr(settings, "extra_calls_per_source", 4)


async def _user(db, **over):
    doc = {
        "email": "jsearch@example.com",
        "primary_role": "Backend Engineer",
        "secondary_roles": [],
        "key_skills": ["Python", "FastAPI"],
        "preferred_locations": ["Dublin, Ireland"],
    }
    doc.update(over)
    res = await db.users.insert_one(doc)
    return await db.users.find_one({"_id": res.inserted_id})


# ── what we search for, from the user's profile and CV ──────────────────────


def test_terms_start_with_the_users_role_then_role_plus_skill():
    terms = indeed.build_search_terms(
        {"primary_role": "Data Analyst", "key_skills": ["SQL", "Power BI", "Excel"]}
    )
    assert terms[0] == "Data Analyst"
    assert terms[1:4] == [
        "Data Analyst SQL",
        "Data Analyst Power BI",
        "Data Analyst Excel",
    ]


def test_terms_use_secondary_roles_too():
    terms = indeed.build_search_terms(
        {"primary_role": "Data Analyst", "secondary_roles": ["BI Developer"]}
    )
    assert terms[:2] == ["Data Analyst", "BI Developer"]


def test_terms_fall_back_to_skills_parsed_from_the_cv():
    user = {
        "primary_role": "Backend Engineer",
        "cv": {
            "structured": {
                "skills": [{"category": "Languages", "items": ["Go", "Rust"]}]
            }
        },
    }
    terms = indeed.build_search_terms(user)
    assert terms[0] == "Backend Engineer"
    assert any("Go" in t or "Rust" in t for t in terms[1:])


def test_user_without_role_or_skills_searches_for_nothing():
    assert indeed.build_search_terms({}) == []


def test_query_joins_term_and_place():
    assert (
        js._query("Data Analyst", "Dublin, Ireland")
        == "Data Analyst in Dublin, Ireland"
    )
    assert js._query("Data Analyst", "  ") == "Data Analyst"


@pytest.mark.parametrize(
    "place,country",
    [
        ("Dublin, Ireland", "ie"),
        ("Berlin, Germany", "de"),
        ("London, United Kingdom", "gb"),
        ("Toronto, Canada", "ca"),
    ],
)
def test_country_sent_to_the_api_comes_from_the_place(place, country):
    assert js.country_code(place) == country


# ── pulling jobs ────────────────────────────────────────────────────────────


@pytest.mark.anyio
async def test_no_key_means_no_call_and_no_error(mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "openwebninja_api_key", "")
    fake = FakeJSearch(monkeypatch)
    out = await js.crawl_jobs_for_user_jsearch(await _user(mongo_db))
    assert out == {"found": 0, "stored": 0, "skipped": 0, "errors": []}
    assert fake.requests == []


@pytest.mark.anyio
async def test_search_request_carries_query_country_and_headers(
    mongo_db, monkeypatch, key
):
    fake = FakeJSearch(monkeypatch)
    await js.crawl_jobs_for_user_jsearch(await _user(mongo_db, key_skills=[]))
    req = fake.requests[0]
    assert req.url.host == "api.openwebninja.com"
    assert req.url.path == "/jsearch/search-v2"
    assert "page" not in req.url.params  # search-v2 pages by cursor only
    assert req.url.params["query"] == "Backend Engineer in Dublin, Ireland"
    assert req.url.params["country"] == "ie"
    assert req.url.params["num_pages"] == "1"
    assert req.headers["x-api-key"] == "test-key-not-real"
    assert "x-rapidapi-key" not in req.headers


@pytest.mark.anyio
async def test_job_is_stored_with_source_and_owner(mongo_db, monkeypatch, key):
    FakeJSearch(monkeypatch)
    user = await _user(mongo_db, key_skills=[])
    out = await js.crawl_jobs_for_user_jsearch(user)
    assert (out["found"], out["stored"], out["errors"]) == (1, 1, [])
    doc = await mongo_db.jobs.find_one({"source": "jsearch"})
    assert doc["title"] == "Backend Engineer 1"
    assert doc["company"] == "Company 1"
    assert doc["location"] == "Dublin, IE"
    assert doc["crawled_by"] == str(user["_id"])
    assert doc["url"] == "https://example.com/jobs/1"
    assert doc["ratings"] == {}


@pytest.mark.anyio
async def test_second_run_is_served_from_cache_and_stores_nothing_twice(
    mongo_db, monkeypatch, key
):
    fake = FakeJSearch(monkeypatch)
    user = await _user(mongo_db, key_skills=[])
    await js.crawl_jobs_for_user_jsearch(user)
    calls = len(fake.requests)
    again = await js.crawl_jobs_for_user_jsearch(user)
    assert len(fake.requests) == calls  # no second paid call
    assert again["stored"] == 0 and again["skipped"] == 1
    assert await mongo_db.jobs.count_documents({"source": "jsearch"}) == 1


@pytest.mark.anyio
async def test_every_location_is_searched_then_a_few_extra_calls(
    mongo_db, monkeypatch, key
):
    monkeypatch.setattr(settings, "extra_calls_per_source", 2)
    fake = FakeJSearch(monkeypatch, jobs=[])
    user = await _user(
        mongo_db,
        secondary_roles=["Data Engineer"],
        preferred_locations=["Dublin", "Berlin", "London"],
    )
    await js.crawl_jobs_for_user_jsearch(user)
    queries = fake.queries()
    assert len(queries) == 3 + 2  # primary role in all 3 places, then 2 extras
    assert queries[:3] == [
        "Backend Engineer in Dublin, Ireland",
        "Backend Engineer in Berlin, Germany",
        "Backend Engineer in London, United Kingdom",
    ]


@pytest.mark.anyio
async def test_user_with_no_locations_makes_no_call(mongo_db, monkeypatch, key):
    fake = FakeJSearch(monkeypatch)
    out = await js.crawl_jobs_for_user_jsearch(
        await _user(mongo_db, preferred_locations=[])
    )
    assert fake.requests == [] and out["found"] == 0


@pytest.mark.anyio
@pytest.mark.parametrize(
    "status,body,kind",
    [
        (429, "You have exceeded the MONTHLY quota", se.QUOTA),
        (429, "slow down", se.RATE_LIMIT),
        (403, "not subscribed", se.AUTH),
        (500, "boom", se.NETWORK),
    ],
)
async def test_api_errors_are_classified(
    mongo_db, monkeypatch, key, status, body, kind
):
    FakeJSearch(monkeypatch, status=status, body=body)
    out = await js.crawl_jobs_for_user_jsearch(await _user(mongo_db))
    assert out["errors"] == [{"source": "jsearch", "kind": kind}]
    assert out["stored"] == 0


@pytest.mark.anyio
async def test_quota_error_stops_the_run_after_one_call(mongo_db, monkeypatch, key):
    fake = FakeJSearch(monkeypatch, status=429, body="quota exceeded")
    user = await _user(mongo_db, preferred_locations=["Dublin", "Berlin"])
    await js.crawl_jobs_for_user_jsearch(user)
    assert len(fake.requests) == 1


@pytest.mark.anyio
async def test_bad_jobs_are_skipped_with_a_reason_each(mongo_db, monkeypatch, key):
    old = (datetime.now(timezone.utc) - timedelta(days=60)).isoformat()
    jobs = [
        _job(1),
        _job(2, job_apply_link=""),  # nowhere to apply
        _job(3, job_description="too short"),  # thin description
        _job(4, job_posted_at_datetime_utc=old),  # older than max_job_age_days
        _job(
            5,
            job_title="Insurance Agent",
            job_description="We sell insurance door to door in sunny places. " * 8,
        ),  # off target
    ]
    monkeypatch.setattr(
        settings, "extra_calls_per_source", 0
    )  # one call, jobs counted once
    FakeJSearch(monkeypatch, jobs=jobs)
    out = await js.crawl_jobs_for_user_jsearch(await _user(mongo_db))
    assert (out["found"], out["stored"], out["skipped"]) == (5, 1, 4)


@pytest.mark.anyio
async def test_storage_cap_for_the_cycle_is_respected(mongo_db, monkeypatch, key):
    FakeJSearch(monkeypatch, jobs=[_job(i) for i in range(1, 6)])
    out = await js.crawl_jobs_for_user_jsearch(await _user(mongo_db), max_stored=2)
    assert out["stored"] == 2
    assert await mongo_db.jobs.count_documents({}) == 2


@pytest.mark.anyio
async def test_cap_of_zero_means_no_call(mongo_db, monkeypatch, key):
    fake = FakeJSearch(monkeypatch)
    await js.crawl_jobs_for_user_jsearch(await _user(mongo_db), max_stored=0)
    assert fake.requests == []


@pytest.mark.anyio
async def test_a_job_stored_for_one_user_is_not_taken_from_another(
    mongo_db, monkeypatch, key
):
    FakeJSearch(monkeypatch)
    a = await _user(mongo_db, email="a@example.com")
    b = await _user(mongo_db, email="b@example.com")
    await js.crawl_jobs_for_user_jsearch(a)
    await js.crawl_jobs_for_user_jsearch(b)
    owners = {d["crawled_by"] async for d in mongo_db.jobs.find({"source": "jsearch"})}
    assert owners == {str(a["_id"]), str(b["_id"])}


def test_jobs_are_read_from_the_v2_shape_and_the_old_list_shape():
    assert js._jobs_of({"data": {"jobs": [{"a": 1}], "cursor": "x"}}) == [{"a": 1}]
    assert js._jobs_of({"data": [{"a": 1}]}) == [{"a": 1}]
    assert js._jobs_of({"data": {}}) == [] and js._jobs_of({}) == []


# ── field mapping ───────────────────────────────────────────────────────────


def test_location_prefers_the_full_location_then_city_parts_then_remote():
    assert js._location_of({"job_location": "Cork, Ireland"}, "x") == "Cork, Ireland"
    assert js._location_of({"job_city": "Cork", "job_country": "IE"}, "x") == "Cork, IE"
    assert js._location_of({"job_is_remote": True}, "x") == "Remote"
    assert js._location_of({}, "Dublin") == "Dublin"


def test_posted_date_parsing():
    assert js._posted_at(
        {"job_posted_at_datetime_utc": "2026-12-01T10:00:00.000Z"}
    ).startswith("2026-12-01T10:00:00")
    assert js._posted_at({"job_posted_at_datetime_utc": "not a date"}) is None
    assert js._posted_at({}) is None
    assert js._too_old(None) is False


# ── how the source shows in the search summary ──────────────────────────────


def test_summary_names_jsearch_when_it_fails_but_others_work():
    ok = {"found": 3, "stored": 3, "skipped": 0, "errors": []}
    bad = {
        "found": 0,
        "stored": 0,
        "skipped": 0,
        "errors": [{"source": "jsearch", "kind": se.QUOTA}],
    }
    s = se.summarize(jooble=ok, ats={"boards": 0}, jsearch=bad)
    assert s["all_failed"] is False
    assert "JSearch is at its limit." in s["message"]
    assert "Jooble" in s["message"]


def test_summary_without_jsearch_is_unchanged():
    ok = {"found": 3, "stored": 3, "skipped": 0, "errors": []}
    s = se.summarize(jooble=ok, ats={"boards": 0})
    assert s["message"] is None and s["all_failed"] is False


def test_all_sources_failing_including_jsearch_is_all_failed():
    bad = lambda src: {
        "found": 0,
        "stored": 0,
        "skipped": 0,
        "errors": [{"source": src, "kind": se.NETWORK}],
    }
    s = se.summarize(
        jooble=bad("jooble"),
        ats={"boards": 0, **bad("ats")},
        jsearch=bad("jsearch"),
    )
    assert s["all_failed"] is True


# ── slow answers ────────────────────────────────────────────────────────────


@pytest.mark.anyio
async def test_a_slow_answer_gets_the_minute_the_provider_asks_for(
    mongo_db, monkeypatch, key
):
    """The provider answers in up to 15 s, sometimes more, and asks for a 60 s limit."""
    FakeJSearch(monkeypatch)
    seen, fake_client = {}, js.httpx.AsyncClient
    monkeypatch.setattr(
        js.httpx, "AsyncClient", lambda **kw: seen.update(kw) or fake_client(**kw)
    )
    await js.crawl_jobs_for_user_jsearch(await _user(mongo_db))
    assert seen["timeout"] >= 60


@pytest.mark.anyio
async def test_slow_answers_in_many_places_end_before_the_page_gives_up(
    mongo_db, monkeypatch, key
):
    """Each place may take a minute. The browser waits five, so later places are left out
    and the user is told; no request is spent on them."""
    clock = {"now": 0.0}
    monkeypatch.setattr(js, "monotonic", lambda: clock["now"], raising=False)
    fake = FakeJSearch(monkeypatch, jobs=[])
    fake_client = js.httpx.AsyncClient

    class Slow:
        def __init__(self, **kw):
            self.inner = fake_client(**kw)

        async def __aenter__(self):
            await self.inner.__aenter__()
            return self

        async def __aexit__(self, *a):
            return await self.inner.__aexit__(*a)

        async def get(self, *a, **kw):
            clock["now"] += 59
            return await self.inner.get(*a, **kw)

    monkeypatch.setattr(js.httpx, "AsyncClient", Slow)
    places = ["Ireland", "Germany", "France", "Spain", "Italy", "Austria", "Poland"]
    user = await _user(mongo_db, preferred_locations=places)
    out = await js.crawl_jobs_for_user_jsearch(user)
    assert clock["now"] < 300
    assert 1 < len(fake.requests) < len(places)
    assert out["errors"] == [{"source": "jsearch", "kind": se.NETWORK}]
