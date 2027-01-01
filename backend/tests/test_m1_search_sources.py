"""Batch M1: job search and sources (#42, #46 to #51, #60, #61). Saved sample data only."""

# ruff: noqa: F811 (the imported "key" fixture)
from datetime import datetime, timezone

import httpx
import pytest
from fastapi import HTTPException

from routes import crawler, jobs
from services import ats_boards_crawler as ats
from services import jsearch_budget, search_cache, search_plan, source_errors
from services import jsearch_crawler as js
from services.markets import location_ok
from services.limits import get_user_usage
from tests.test_jsearch_search import FakeJSearch, _job, _user, key  # noqa: F401


def _cards(*countries):
    return {
        "markets": [{"country": c, "active": True, "cities": []} for c in countries]
    }


# ── #42: no source searched, no charge ─────────────────────────────


@pytest.mark.anyio
async def test_a_search_that_reached_no_source_is_not_charged(
    mongo_db, monkeypatch, key
):
    async def capped(*a, **k):
        raise search_plan.MonthlyCapReached()

    monkeypatch.setattr(jsearch_budget, "reserve", capped)
    monkeypatch.setattr(crawler.settings, "jooble_enabled", False)
    user = await _user(mongo_db)
    web = FakeJSearch(monkeypatch)

    with pytest.raises(HTTPException) as refused:
        await crawler.manual_search(user=user)

    assert refused.value.status_code == 503
    assert not web.requests
    assert (await get_user_usage(str(user["_id"])))["searches_used"] == 0


@pytest.mark.anyio
async def test_an_answer_with_no_jobs_is_charged(mongo_db, monkeypatch, key):
    monkeypatch.setattr(crawler.settings, "jooble_enabled", False)
    user = await _user(mongo_db)
    FakeJSearch(monkeypatch, jobs=[])
    await crawler.manual_search(user=user)
    assert (await get_user_usage(str(user["_id"])))["searches_used"] == 1


@pytest.mark.anyio
async def test_one_empty_answer_then_a_failure_is_charged(mongo_db, monkeypatch, key):
    monkeypatch.setattr(crawler.settings, "jooble_enabled", False)
    user = await _user(mongo_db, **_cards("Ireland", "Germany"))
    web = FakeJSearch(monkeypatch, jobs=[])
    crawl = js.crawl_jobs_for_user_jsearch

    async def fail_after_the_first(*a, **k):
        reserve = jsearch_budget.reserve

        async def counted(*a, **k):
            web.status = 500 if web.requests else 200
            return await reserve(*a, **k)

        monkeypatch.setattr(jsearch_budget, "reserve", counted)
        return await crawl(*a, **k)

    monkeypatch.setattr(crawler, "crawl_jobs_for_user_jsearch", fail_after_the_first)
    answer = await crawler.manual_search(user=user)
    assert len(web.requests) > 1 and answer["source_errors"]
    assert (await get_user_usage(str(user["_id"])))["searches_used"] == 1


@pytest.mark.anyio
async def test_a_board_that_answered_beside_one_that_failed_was_searched(
    mongo_db, monkeypatch
):
    user = await _user(mongo_db, ats_boards=["lever:good", "lever:bad"])

    async def feed(client, slug):
        if slug == "bad":
            raise httpx.ConnectError("down")
        return []

    monkeypatch.setitem(ats._FETCHERS, "lever", feed)
    both = await ats.crawl_jobs_for_user_ats_boards(user)
    user = await _user(mongo_db, email="b@example.com", ats_boards=["lever:bad"])
    bad = await ats.crawl_jobs_for_user_ats_boards(user)
    jooble = {"found": 0, "stored": 0, "errors": [{"source": "jooble", "kind": "auth"}]}
    assert not source_errors.summarize(jooble=jooble, ats=both)["all_failed"]
    assert source_errors.summarize(jooble=jooble, ats=bad)["all_failed"]


# ── #46 and #47: JSearch remote and salary ─────────────────────────


@pytest.mark.anyio
async def test_remote_search_asks_for_remote_jobs_in_the_users_own_country(
    mongo_db, monkeypatch, key
):
    user = await _user(mongo_db, **_cards("Remote", "Ireland"))
    web = FakeJSearch(monkeypatch)
    await js.crawl_jobs_for_user_jsearch(user)
    sent = {r.url.params["query"]: r.url.params for r in web.requests}
    remote = next(p for q, p in sent.items() if q.endswith("in Remote"))
    local = next(p for q, p in sent.items() if q.endswith("in Ireland"))
    assert remote["work_from_home"] == "true" and remote["country"] == "ie"
    assert "work_from_home" not in local


@pytest.mark.anyio
async def test_remote_search_skips_a_switched_off_country(mongo_db, monkeypatch, key):
    cards = _cards("Germany", "Remote", "Ireland")
    cards["markets"][0]["active"] = False
    user = await _user(mongo_db, **cards)
    web = FakeJSearch(monkeypatch)
    await js.crawl_jobs_for_user_jsearch(user)
    assert {r.url.params["country"] for r in web.requests} == {"ie"}


@pytest.mark.anyio
async def test_remote_search_is_not_answered_from_an_older_search_of_all_jobs(
    mongo_db, monkeypatch, key
):
    user = await _user(mongo_db, **_cards("Remote"))
    old = search_cache.make_key("jsearch", ("Backend Engineer in Remote", "us"))
    await mongo_db.search_cache.insert_one(
        {
            "_id": old,
            "data": {"data": {"jobs": []}},
            "fetched_at": datetime.now(timezone.utc),
        }
    )
    web = FakeJSearch(monkeypatch)
    await js.crawl_jobs_for_user_jsearch(user)
    assert "Backend Engineer in Remote" in web.queries()


@pytest.mark.parametrize(
    "fields,shown",
    [
        ({"job_salary": "€60k - €80k"}, "€60k - €80k"),
        (
            {
                "job_min_salary": 60000,
                "job_max_salary": 80000,
                "job_salary_currency": "EUR",
                "job_salary_period": "YEAR",
            },
            "EUR 60,000 - 80,000 per year",
        ),
        ({"job_min_salary": 25.5, "job_salary_period": "HOUR"}, "25.5 per hour"),
        (
            {
                "job_min_salary": 60000.0,
                "job_max_salary": 80000.0,
                "job_salary_currency": "EUR",
                "job_salary_period": "YEAR",
            },
            "EUR 60,000 - 80,000 per year",
        ),
        ({"job_min_salary": 25.4567, "job_salary_period": "HOUR"}, "25.46 per hour"),
        ({"job_salary_string": "$60,000.00 - $80,000.0"}, "$60,000 - $80,000"),
        # A dot before three zeros is a thousands mark, not a decimal.
        ({"job_salary_string": "60.000 - 80.000 \u20ac"}, "60.000 - 80.000 \u20ac"),
        (
            {"job_salary_string": "€60K a year", "job_salary": 60000},
            "€60K a year",
        ),
        (
            {"job_salary": 85000, "job_salary_currency": "USD"},
            "USD 85,000",
        ),
        # A number with no currency and no period says nothing.
        ({"job_salary": 85000}, ""),
        ({"job_salary": "85000"}, ""),
        ({"job_salary_string": "60K - 80K"}, ""),
        ({"job_min_salary": 60000, "job_max_salary": 80000}, ""),
        ({}, ""),
    ],
)
@pytest.mark.anyio
async def test_jsearch_salary_reaches_the_jobs_answer(
    mongo_db, monkeypatch, key, fields, shown
):
    user = await _user(mongo_db)
    FakeJSearch(monkeypatch, jobs=[_job(1, **fields)])
    await js.crawl_jobs_for_user_jsearch(user)
    job = await mongo_db.jobs.find_one({})
    assert jobs._format_job(job, str(user["_id"]))["salary_text"] == shown


# ── #48, #49, #51: where a job is ──────────────────────────────────


@pytest.mark.parametrize(
    "country,where",
    [
        ("France", "Paris"),
        ("Spain", "Barcelona"),
        ("Sweden", "Stockholm"),
        ("Germany", "Cologne"),
        ("India", "Gurugram"),
        ("United Kingdom", "Cambridge"),
        ("Portugal", "Remote - Porto"),
        ("France", "Lisbon / Paris (Hybrid)"),
    ],
)
def test_a_city_alone_names_its_country(country, where):
    assert location_ok(_cards(country), where)


@pytest.mark.parametrize(
    "country,where",
    [
        ("France", "Paris, TX"),
        ("United Kingdom", "Cambridge, MA"),
        ("Spain", "Valencia, Venezuela"),
        ("France", "Barcelona"),
        ("United Kingdom", "Cambridge MA"),
        ("United Kingdom", "Boston / Cambridge"),
        ("United Kingdom", "Cambridge, Ontario"),
        ("United Kingdom", "Birmingham AL"),
        ("France", "Paris TX"),
        ("Portugal", "Porto Alegre"),
        ("Portugal", "Porto Velho - Remote"),
        ("Spain", "Valencia, Carabobo"),
        ("Greece", "Athens GA"),
        ("Austria", "Vienna VA"),
    ],
)
def test_a_city_elsewhere_still_does_not_match(country, where):
    assert not location_ok(_cards(country), where)


@pytest.mark.parametrize("where", ["Cambridge", "London", "Remote - Cambridge"])
def test_the_sources_own_country_beats_a_city_name(where):
    uk = _cards("United Kingdom")
    assert not location_ok(uk, where, country="United States", remote=True)
    assert location_ok(uk, where, country="United Kingdom", remote=True)


@pytest.mark.parametrize("country", ["Ireland", "United Kingdom"])
def test_a_job_listed_for_two_countries_reaches_both(country):
    assert location_ok(_cards(country), "Dublin, Ireland; London, United Kingdom")


@pytest.mark.parametrize(
    "where", ["Remote - Ireland", "Dublin, Ireland (Remote)", "Dublin, Ireland; Remote"]
)
def test_remote_in_the_users_own_country_matches(where):
    assert location_ok(_cards("Ireland"), where)


# ── #50: every location a board lists ──────────────────────────────

TEXT = "We build Python and FastAPI services for logistics customers. " * 5
ASHBY = {
    "jobs": [
        {
            "title": "Backend Engineer",
            "jobUrl": "https://jobs.ashbyhq.com/acme/1",
            "location": "San Francisco",
            "secondaryLocations": [{"location": "Dublin, Ireland"}],
            "descriptionPlain": TEXT,
        }
    ]
}
LEVER = [
    {
        "text": "Backend Engineer",
        "hostedUrl": "https://jobs.lever.co/acme/2",
        "categories": {
            "location": "London, UK",
            "allLocations": ["London, UK", "Dublin, Ireland"],
        },
        "descriptionPlain": TEXT,
    },
    {
        "text": "Backend Engineer II",
        "hostedUrl": "https://jobs.lever.co/acme/3",
        "categories": {"location": "Ireland"},
        "workplaceType": "remote",
        "descriptionPlain": TEXT,
    },
]


def _board(monkeypatch, payload):
    real = httpx.AsyncClient
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json=payload))
    monkeypatch.setattr(
        ats.httpx, "AsyncClient", lambda **kw: real(transport=transport)
    )


@pytest.mark.parametrize(
    "board,payload,stored",
    [
        ("ashby:acme", ASHBY, ["Dublin, Ireland"]),
        ("lever:acme", LEVER, ["Dublin, Ireland", "Ireland (Remote)"]),
    ],
)
@pytest.mark.anyio
async def test_a_job_in_a_second_location_is_found(
    mongo_db, monkeypatch, board, payload, stored
):
    user = await _user(mongo_db, ats_boards=[board], **_cards("Ireland"))
    _board(monkeypatch, payload)
    await ats.crawl_jobs_for_user_ats_boards(user)
    found = [j["location"] async for j in mongo_db.jobs.find({})]
    assert sorted(found) == stored


async def _places(fetch, payload):
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json=payload))
    async with httpx.AsyncClient(transport=transport) as client:
        return (await fetch(client, "acme"))[0]["locations"]


@pytest.mark.parametrize(
    "fields,place",
    [
        ({"isRemote": True, "workplaceType": "Hybrid"}, "Dublin, Ireland"),
        ({"isRemote": True, "workplaceType": "Remote"}, "Dublin, Ireland (Remote)"),
        ({"isRemote": True}, "Dublin, Ireland (Remote)"),
    ],
)
@pytest.mark.anyio
async def test_an_ashby_hybrid_job_is_not_called_remote(fields, place):
    """Ashby sets isRemote for hybrid jobs too; workplaceType tells them apart."""
    job = {"title": "Backend Engineer", "location": "Dublin, Ireland", **fields}
    assert await _places(ats._fetch_ashby, {"jobs": [job]}) == [place]


@pytest.mark.anyio
async def test_a_boards_own_country_is_written_beside_the_city():
    def at(city, country):
        return {
            "location": city,
            "address": {"postalAddress": {"addressCountry": country}},
        }

    ashby = at("Cambridge", "USA") | {
        "secondaryLocations": [
            {"location": "Dublin", "address": {"addressCountry": "Ireland"}},
            {"location": "Paris, France", "address": {"addressCountry": "France"}},
            {"location": "Porto", "address": None},
        ]
    }
    assert await _places(ats._fetch_ashby, {"jobs": [ashby]}) == [
        "Cambridge, United States",
        "Dublin, Ireland",
        "Paris, France",
        "Porto",
    ]
    lever = {
        "country": "GB",
        "categories": {
            "location": "Cambridge",
            "allLocations": ["Cambridge", "Valencia"],
        },
    }
    assert await _places(ats._fetch_lever, [lever]) == [
        "Cambridge, United Kingdom",
        "Valencia",
    ]


# ── #60: large boards ──────────────────────────────────────────────


@pytest.mark.anyio
async def test_a_job_late_in_a_large_board_is_not_cut(mongo_db, monkeypatch):
    calls = []

    async def feed(client, slug):
        calls.append(slug)
        return [{"title": str(n), "full_text": "x" * 12000} for n in range(1600)]

    monkeypatch.setitem(ats._FETCHERS, "greenhouse", feed)
    for _ in range(2):  # the second read is from the cache: 19 MB of text fits
        listings = await ats._board_listings(None, "greenhouse", "big", 3600)
        assert [listings[0]["title"], listings[-1]["title"]] == ["0", "1599"]
    assert calls == ["big"]


# ── #61: Software Engineer and its neighbours ──────────────────────


@pytest.mark.parametrize(
    "title,fits",
    [
        ("Backend Engineer", True),
        ("Back-End Developer", True),
        ("Full Stack Engineer", True),
        ("Senior Full-Stack Developer, Payments", True),
        ("Frontend Engineer", False),
        ("Data Engineer", False),
        ("Backend Sales Engineer", False),
    ],
)
def test_software_engineer_takes_backend_and_full_stack(title, fits):
    user = {"primary_role": "Software Engineer", "key_skills": ["Python"]}
    assert ats.title_matches_role(user, title) is fits
