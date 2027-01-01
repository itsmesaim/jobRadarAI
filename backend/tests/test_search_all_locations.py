"""Every search run covers ALL active locations in Jooble, Indeed and JSearch.
The primary role goes to every location first; other roles and skills share a few extra calls.
No network: each client is an httpx.MockTransport."""

import json
from urllib.parse import parse_qs

import httpx
import pytest

from config import settings
from services import jooble_crawler as jooble
from services import jsearch_crawler as js
from services import source_errors as se
from services.countries import COUNTRIES, ISO_CODES

# 5 locations across 3 countries
CARDS = [
    {"country": "Ireland", "cities": ["Dublin", "Cork"], "active": True},
    {"country": "Spain", "cities": ["Madrid", "Barcelona"], "active": True},
    {"country": "Poland", "cities": [], "active": True},
    {
        "country": "Kuwait",
        "cities": ["Kuwait City"],
        "active": False,
    },  # off: never searched
]
PLACES = [
    "Dublin, Ireland", "Cork, Ireland", "Madrid, Spain", "Barcelona, Spain", "Poland",
]  # fmt: skip


async def _user(db, **over):
    doc = {
        "email": "t@example.com", "primary_role": "Software Engineer",
        "secondary_roles": ["Data Engineer"], "experience_level": "mid",
        "key_skills": ["Python", "TypeScript"], "markets": CARDS, **over,
    }  # fmt: skip
    res = await db.users.insert_one(doc)
    return await db.users.find_one({"_id": res.inserted_id})


class Wire:
    """Replace one crawler module's httpx client; remember every request it would have made."""

    def __init__(self, monkeypatch, module, reply):
        self.requests: list[httpx.Request] = []
        real = httpx.AsyncClient

        def handler(request):
            self.requests.append(request)
            return httpx.Response(200, json=reply)

        monkeypatch.setattr(
            module.httpx,
            "AsyncClient",
            lambda **kw: real(transport=httpx.MockTransport(handler)),
        )

        async def no_wait(*a, **k):
            return None

        if hasattr(module, "asyncio"):
            monkeypatch.setattr(module.asyncio, "sleep", no_wait)


@pytest.fixture(autouse=True)
def keys(monkeypatch):
    monkeypatch.setattr(settings, "jooble_api_key", "k-not-real")
    monkeypatch.setattr(settings, "openwebninja_api_key", "k-not-real")
    monkeypatch.setattr(settings, "extra_calls_per_source", 4)
    # JSearch shares its month out by day: with the real 200, days 1 to 9 leave room for
    # fewer than 4 extras. Enough for 9 calls on any day.
    monkeypatch.setattr(settings, "jsearch_monthly_cap", 400)
    monkeypatch.setattr(settings, "jsearch_monthly_total_cap", 1000)


def jooble_wire(mp):
    return Wire(mp, jooble, {"jobs": []})


def jsearch_wire(mp):
    return Wire(mp, js, {"status": "OK", "data": {"jobs": []}})


def places(w, source):
    if source == "jooble":
        return [json.loads(r.content)["location"] for r in w.requests]
    return [r.url.params["query"].split(" in ", 1)[1] for r in w.requests]


CRAWL = {
    "jooble": (jooble_wire, lambda u: jooble.crawl_jobs_for_user_jooble(u)),
    "jsearch": (jsearch_wire, lambda u: js.crawl_jobs_for_user_jsearch(u)),
}


@pytest.mark.anyio
@pytest.mark.parametrize("source", ["jooble", "jsearch"])
async def test_all_five_locations_are_searched_in_every_source(
    mongo_db, monkeypatch, source
):
    wire, crawl = CRAWL[source]
    w = wire(monkeypatch)
    res = await crawl(await _user(mongo_db))
    got = places(w, source)
    first_five = got[:5]  # the primary role, once per location, before anything else
    for place in PLACES:
        assert any(place.split(",")[0] in g for g in first_five), (place, first_five)
    assert len(set(first_five)) == 5
    assert len(got) == 5 + 4  # then exactly 4 extra calls for other roles and skills
    assert res["errors"] == []


@pytest.mark.anyio
@pytest.mark.parametrize("source", ["jooble", "jsearch"])
async def test_extra_calls_are_zero_means_primary_role_only_everywhere(
    mongo_db, monkeypatch, source
):
    monkeypatch.setattr(settings, "extra_calls_per_source", 0)
    wire, crawl = CRAWL[source]
    w = wire(monkeypatch)
    await crawl(await _user(mongo_db))
    assert len(w.requests) == 5


@pytest.mark.anyio
@pytest.mark.parametrize("source", ["jooble", "jsearch"])
async def test_a_second_run_costs_nothing_for_cached_pairs(
    mongo_db, monkeypatch, source
):
    wire, crawl = CRAWL[source]
    w = wire(monkeypatch)
    user = await _user(mongo_db)
    await crawl(user)
    first = len(w.requests)
    await crawl(user)
    # the 9 pairs of run 1 are free; run 2 may only spend its own 4 extras on new pairs
    assert first == 9 and len(w.requests) - first <= 4


@pytest.mark.anyio
@pytest.mark.parametrize("source", ["jooble", "jsearch"])
async def test_monthly_cap_keeps_serving_cache_and_tells_the_admin_once(
    mongo_db, monkeypatch, source
):
    told = []
    monkeypatch.setattr(se, "send_source_alert_email", lambda **kw: told.append(kw))
    monkeypatch.setattr(settings, "admin_email", "admin@example.com")
    monkeypatch.setattr(settings, f"{source}_monthly_cap", 3)
    wire, crawl = CRAWL[source]
    w = wire(monkeypatch)
    user = await _user(mongo_db)
    first = await crawl(user)
    assert len(w.requests) == 3  # the cap, no more
    assert first["errors"] == []  # users are told nothing
    await crawl(user)
    assert len(w.requests) == 3  # still capped; the 3 cached pairs were free
    cap_mails = [t for t in told if t["kind"] == "monthly_cap"]
    # Jooble tells the admin once; JSearch never mails for its cap (the usage page shows it)
    assert cap_mails == (
        [{"source": "jooble", "kind": "monthly_cap"}] if source == "jooble" else []
    )


# ── country codes for JSearch ───────────────────────────────────────────────


@pytest.mark.parametrize(
    "place,code",
    [
        ("Madrid, Spain", "es"),
        ("Barcelona, Spain", "es"),
        ("Warsaw, Poland", "pl"),
        ("Poland", "pl"),
        ("Kuwait City, Kuwait", "kw"),
        ("Kuwait", "kw"),
        ("Karachi, Pakistan", "pk"),
        ("Pakistan", "pk"),
        ("Dublin, Ireland", "ie"),
        ("Pune, India", "in"),
        ("Saudi Arabia", "sa"),
        ("Remote", "us"),
        ("Austin, TX", "us"),
        ("Atlanta, Georgia", "us"),
        ("Tbilisi, Georgia", "ge"),
        ("Santa Fe, New Mexico", "us"),
    ],
)
def test_jsearch_gets_the_right_country(place, code):
    assert js.country_code(place) == code


def test_every_country_on_the_list_has_one_code_and_finds_itself():
    assert set(ISO_CODES) == set(COUNTRIES)
    assert len(set(ISO_CODES.values())) == len(ISO_CODES)
    for name, code in ISO_CODES.items():
        assert len(code) == 2 and code.islower()
        city = (
            "Tbilisi" if name == "Georgia" else "Somewhere"
        )  # "Georgia" alone means the US state
        assert js.country_code(f"{city}, {name}") == code, name


@pytest.mark.anyio
async def test_jsearch_sends_the_country_of_each_place(mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "extra_calls_per_source", 0)
    w = jsearch_wire(monkeypatch)
    await js.crawl_jobs_for_user_jsearch(await _user(mongo_db))
    sent = {
        r.url.params["query"].split(" in ", 1)[1]: r.url.params["country"]
        for r in w.requests
    }
    assert sent == {
        "Dublin, Ireland": "ie", "Cork, Ireland": "ie", "Madrid, Spain": "es",
        "Barcelona, Spain": "es", "Poland": "pl",
    }  # fmt: skip


# The first location filled the scheduled cap, so the others were never asked.
def _full_page(prefix):
    jd = "We build Python services for logistics customers. " * 8
    calls = {"n": 0}

    def jobs():
        calls["n"] += 1
        return [
            {
                "job_title": f"Software Engineer {calls['n']}-{i}",
                "employer_name": f"{prefix} {calls['n']}-{i}",
                "job_description": jd,
                "job_apply_link": f"https://example.com/{calls['n']}/{i}",
                "title": f"Software Engineer {calls['n']}-{i}",
                "company": f"{prefix} {calls['n']}-{i}",
                "link": f"https://example.com/{calls['n']}/{i}",
                "snippet": jd,
            }
            for i in range(10)
        ]

    return jobs


@pytest.mark.anyio
@pytest.mark.parametrize("source", ["jooble", "jsearch"])
async def test_a_small_cap_is_shared_by_every_location(mongo_db, monkeypatch, source):
    module = {"jooble": jooble, "jsearch": js}[source]
    jobs = _full_page(source)
    w = Wire(monkeypatch, module, {})
    real = httpx._client.AsyncClient

    def handler(request):
        w.requests.append(request)
        found = jobs()
        if source == "jsearch":  # each search finds jobs that are really there
            place = request.url.params["query"].split(" in ", 1)[1]
            found = [{**j, "job_location": place} for j in found]
        body = {"jobs": found} if source == "jooble" else {"data": {"jobs": found}}
        return httpx.Response(200, json=body)

    monkeypatch.setattr(
        module.httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(handler)),
    )
    if source == "jooble":

        async def page_text(client, url):
            return "We build Python services for logistics customers. " * 8

        monkeypatch.setattr(jooble, "_fetch_full_text", page_text)
    user = await _user(mongo_db, secondary_roles=[], key_skills=[])
    crawl = getattr(module, f"crawl_jobs_for_user_{source}")
    res = await crawl(user, max_stored=8)

    stored = [j["search_location"] async for j in mongo_db.jobs.find()]
    assert set(stored) == set(PLACES), stored
    assert res["stored"] == 8
