"""Crawler parsing and storing, with fake HTTP (no real Jooble/Indeed/ATS call).

Covers: ATS board URL parsing, Greenhouse/Lever/Ashby response parsing, the
keyword relevance gate, Indeed country detection, search terms, and one full
ATS crawl into the test db (skip rules, dedup, cap, posted_at parsing).
"""

import httpx
import pytest

from services import ats_boards_crawler as ats
from services import jobsapi_indeed_crawler as indeed
from services import jooble_crawler as jooble
from services.job_dedup import content_fingerprint, hash_url

PY_JD = "We build Python and FastAPI services for logistics customers. " * 4


# ── ATS board entry parsing ─────────────────────────────────────────────────


@pytest.mark.parametrize(
    "entry,expected",
    [
        ("greenhouse:stripe", ("greenhouse", "stripe")),
        ("Lever:netflix/", ("lever", "netflix")),
        ("ashby:openai", ("ashby", "openai")),
        ("stripe", ("greenhouse", "stripe")),  # bare slug defaults to Greenhouse
        ("https://boards.greenhouse.io/stripe/jobs/1", ("greenhouse", "stripe")),
        ("https://job-boards.greenhouse.io/figma", ("greenhouse", "figma")),
        ("https://jobs.lever.co/unlimit/abc-123", ("lever", "unlimit")),
        ("https://jobs.ashbyhq.com/openai/xyz", ("ashby", "openai")),
        ("https://api.ashbyhq.com/posting-api/job-board/ramp", ("ashby", "ramp")),
        ("workday:acme", None),  # unsupported ATS
        ("https://example.com/careers", None),
        ("https://boards.greenhouse.io/", None),  # no slug
        ("", None),
        ("   ", None),
    ],
)
def test_parse_ats_board(entry, expected):
    assert ats.parse_ats_board(entry) == expected


def test_boards_for_user_dedups_same_board():
    user = {
        "ats_boards": [
            "stripe",
            "greenhouse:stripe",
            "https://boards.greenhouse.io/stripe",
            "junk:x",
            "lever:a",
        ]
    }
    assert ats._boards_for_user(user) == [("greenhouse", "stripe"), ("lever", "a")]


# ── board API response parsing (fake HTTP) ──────────────────────────────────


def _client(routes: dict):
    """routes: url-prefix -> (status, json body)."""

    def handler(req):
        for prefix, (status, body) in routes.items():
            if str(req.url).startswith(prefix):
                return httpx.Response(status, json=body)
        return httpx.Response(404, json={})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.mark.anyio
async def test_greenhouse_parse():
    body = {
        "jobs": [
            {
                "title": "Backend Engineer",
                "absolute_url": "https://boards.greenhouse.io/acme/jobs/1",
                "company_name": "Acme",
                "location": {"name": "Berlin"},
                "content": "<p>Python &amp; FastAPI</p>",
                "first_published": "2026-12-01T10:00:00Z",
            }
        ]
    }
    async with _client(
        {"https://boards-api.greenhouse.io/v1/boards/acme/": (200, body)}
    ) as c:
        jobs = await ats._fetch_greenhouse(c, "acme")
    assert len(jobs) == 1
    j = jobs[0]
    assert (j["title"], j["company"], j["location"], j["source"]) == (
        "Backend Engineer",
        "Acme",
        "Berlin",
        "greenhouse",
    )
    assert j["full_text"] == "Python & FastAPI"


@pytest.mark.anyio
async def test_greenhouse_unknown_board_is_empty_not_error():
    async with _client({}) as c:
        assert await ats._fetch_greenhouse(c, "nope") == []


@pytest.mark.anyio
async def test_greenhouse_escaped_html_is_decoded():
    body = {
        "jobs": [
            {
                "title": "Dev",
                "absolute_url": "https://x/1",
                "content": "&lt;p&gt;We&#39;re hiring &lt;strong&gt;Python&lt;/strong&gt;&lt;/p&gt;",
            }
        ]
    }
    async with _client({"https://boards-api.greenhouse.io/": (200, body)}) as c:
        jobs = await ats._fetch_greenhouse(c, "acme")
    assert jobs[0]["full_text"] == "We're hiring Python"


@pytest.mark.anyio
async def test_lever_falls_back_to_eu_api():
    eu = [
        {
            "text": "Data Engineer",
            "hostedUrl": "https://jobs.eu.lever.co/acme/1",
            "categories": {"location": "Dublin"},
            "descriptionPlain": "Spark and Python",
            "createdAt": 1764583200000,
        }
    ]
    async with _client(
        {
            "https://api.lever.co/": (404, {}),
            "https://api.eu.lever.co/": (200, eu),
        }
    ) as c:
        jobs = await ats._fetch_lever(c, "acme")
    assert [j["title"] for j in jobs] == ["Data Engineer"]
    assert jobs[0]["location"] == "Dublin" and jobs[0]["posted_at"] == 1764583200000


@pytest.mark.anyio
async def test_ashby_skips_unlisted_and_marks_remote():
    body = {
        "jobs": [
            {"title": "Hidden", "isListed": False, "jobUrl": "https://x/h"},
            {
                "title": "SRE",
                "jobUrl": "https://x/1",
                "location": "London",
                "isRemote": True,
                "descriptionPlain": "k8s",
            },
            {
                "title": "PM",
                "jobUrl": "https://x/2",
                "workplaceType": "Remote",
                "descriptionPlain": "roadmaps",
            },
        ]
    }
    async with _client({"https://api.ashbyhq.com/": (200, body)}) as c:
        jobs = await ats._fetch_ashby(c, "acme")
    assert [(j["title"], j["location"]) for j in jobs] == [
        ("SRE", "London (Remote)"),
        ("PM", "Remote"),
    ]


def test_clean_html():
    assert (
        jooble._clean_html("<b>Hi</b>&nbsp;there   &amp; <i>you</i>")
        == "Hi there & you"
    )


# ── relevance gate ──────────────────────────────────────────────────────────

USER = {"primary_role": "Backend Engineer", "key_skills": ["Python", "FastAPI"]}


def test_relevant_when_a_key_skill_appears():
    assert jooble._is_relevant_job("We use python daily", "", USER)
    assert indeed._is_relevant_job("We use python daily", USER)


def test_irrelevant_when_no_skill_and_no_role_word():
    text = "Forklift driver for our warehouse night shift"
    assert not jooble._is_relevant_job(text, "", USER)
    assert not indeed._is_relevant_job(text, USER)


def test_role_word_alone_keeps_job():
    assert jooble._is_relevant_job("Backend team needs help", "", USER)


def test_skills_fall_back_to_cv():
    user = {"cv": {"structured": {"skills": ["Kubernetes", "HTML5"]}}}
    assert jooble._is_relevant_job("We run kubernetes", "", user)


def test_short_skill_does_not_match_inside_words():
    user = {"primary_role": "Backend Engineer", "key_skills": ["Go"]}
    text = "Good communication for our Google Ads team"
    assert not jooble._is_relevant_job(text, "", user)
    assert not indeed._is_relevant_job(text, user)


@pytest.mark.parametrize(
    "skill,text",
    [
        ("Go", "Services written in Go and Rust"),
        ("API", "Design REST APIs"),
        ("C++", "Modern C++ codebase"),
        ("C#", "C#/.NET backend"),
        (".NET", "C#/.NET backend"),
        ("Node.js", "Node.js, TypeScript"),
        ("Python", "PYTHON (3.12)"),
    ],
)
def test_whole_word_skill_still_matches(skill, text):
    user = {"primary_role": "Engineer", "key_skills": [skill]}
    assert jooble._is_relevant_job(text, "", user)
    assert indeed._is_relevant_job(text, user)


# ── Indeed location helpers ─────────────────────────────────────────────────


@pytest.mark.parametrize(
    "loc,code",
    [
        ("Dublin, Ireland", "ie"),
        ("Bengaluru", "in"),
        ("Dubai", "ae"),
        ("London, UK", "gb"),
        ("Berlin", "de"),
        ("Amsterdam", "nl"),
        ("Toronto", "ca"),
        ("Sydney", "au"),
        ("Singapore", "sg"),
        ("Paris", "fr"),
        ("Remote", "us"),
        ("Austin, TX", "us"),
    ],
)
def test_detect_country_code(loc, code):
    assert indeed._detect_country_code(loc) == code


@pytest.mark.parametrize(
    "loc", ["Milwaukee, WI", "Indianapolis, Indiana", "Duke University, NC"]
)
def test_us_cities_not_detected_as_other_country(loc):
    assert indeed._detect_country_code(loc) == "us"


@pytest.mark.parametrize(
    "loc,expected",
    [
        ("Remote - Worldwide", "Remote"),
        ("Anywhere in Europe", "Remote"),
        ("Europe", "Europe"),
        ("Berlin, Germany", "Berlin, Germany"),
    ],
)
def test_detect_location_string(loc, expected):
    assert indeed._detect_location_string(loc) == expected


def test_skip_jobsapi(monkeypatch):
    monkeypatch.setattr(indeed.settings, "jobsapi_key", "")
    assert indeed._skip_jobsapi(None, "x") == {
        "found": 0,
        "stored": 0,
        "skipped": 0,
        "errors": [{"source": "indeed", "kind": "missing_key"}],
    }
    monkeypatch.setattr(indeed.settings, "jobsapi_key", "k")
    assert indeed._skip_jobsapi(None, "x") is None
    assert indeed._skip_jobsapi(0, "x") is not None  # cap already reached


# ── search terms ────────────────────────────────────────────────────────────


def test_search_terms_roles_and_skills_unique_and_capped():
    user = {
        "primary_role": "Backend Engineer",
        "secondary_roles": ["Backend Engineer", "SRE"],
        "key_skills": ["Python", "Go", "AWS", "Docker"],
    }
    terms = jooble._build_search_terms(user)
    assert terms[0] == "Backend Engineer"
    assert "Backend Engineer Python" in terms and "SRE AWS" in terms
    assert len(terms) == len(set(terms)) <= 12
    assert len(indeed._build_search_terms(user)) <= 10


def test_search_terms_without_role_use_skills():
    assert jooble._build_search_terms({"key_skills": ["Python", "SQL"]}) == [
        "Python",
        "SQL",
    ]


def test_search_terms_empty_profile():
    assert jooble._build_search_terms({}) == []


# ── full ATS crawl into the test db ─────────────────────────────────────────


def _listing(title, url, text=PY_JD, company="Acme", location="Berlin", posted=None):
    return {
        "title": title,
        "url": url,
        "company": company,
        "location": location,
        "full_text": text,
        "snippet": text[:400],
        "posted_at": posted,
        "source": "greenhouse",
        "query": "greenhouse:acme",
    }


@pytest.fixture
async def ats_user(mongo_db):
    res = await mongo_db.users.insert_one(
        {
            "email": "tester@example.com",
            "primary_role": "Backend Engineer",
            "key_skills": ["Python"],
            "ats_boards": ["greenhouse:acme"],
        }
    )
    return {"_id": res.inserted_id}


@pytest.mark.anyio
async def test_ats_crawl_stores_filters_and_dedups(mongo_db, ats_user, monkeypatch):
    uid = str(ats_user["_id"])
    # already stored by Jooble, written differently ("GmbH", ", Germany")
    await mongo_db.jobs.insert_one(
        {
            "crawled_by": uid,
            "url_hash": hash_url("https://jooble.org/desc/7"),
            "content_fingerprint": content_fingerprint(
                "Platform Engineer", "Acme GmbH", "Berlin, Germany"
            ),
        }
    )
    listings = [
        _listing(
            "Backend Engineer",
            "https://boards.greenhouse.io/acme/jobs/1",
            posted=1764583200000,
        ),  # Lever-style ms epoch
        _listing(
            "Platform Engineer", "https://boards.greenhouse.io/acme/jobs/2"
        ),  # dup
        _listing(
            "Forklift Driver",
            "https://boards.greenhouse.io/acme/jobs/3",
            text="Warehouse night shift, forklift licence needed. " * 4,
        ),
        _listing("Too Short", "https://boards.greenhouse.io/acme/jobs/4", text="tiny"),
        _listing("No Url", ""),
    ]

    async def fake_fetch(client, slug):
        return listings

    monkeypatch.setitem(ats._FETCHERS, "greenhouse", fake_fetch)
    r = await ats.crawl_jobs_for_user_ats_boards(ats_user)
    assert (r["found"], r["stored"], r["skipped"], r["boards"]) == (5, 1, 4, 1)

    doc = await mongo_db.jobs.find_one({"crawled_by": uid, "title": "Backend Engineer"})
    assert doc["posted_at"].startswith("2025-12-01")
    assert doc["source"] == "greenhouse" and doc["ratings"] == {}

    again = await ats.crawl_jobs_for_user_ats_boards(ats_user)  # idempotent
    assert again["stored"] == 0
    assert await mongo_db.jobs.count_documents({"crawled_by": uid}) == 2


@pytest.mark.anyio
async def test_ats_crawl_respects_cap_and_board_errors(mongo_db, ats_user, monkeypatch):
    await mongo_db.users.update_one(
        {"_id": ats_user["_id"]},
        {"$set": {"ats_boards": ["greenhouse:acme", "lever:boom"]}},
    )

    async def fake_gh(client, slug):
        return [
            _listing(
                f"Backend Developer {i}", f"https://boards.greenhouse.io/acme/jobs/{i}"
            )
            for i in range(5)
        ]

    async def boom(client, slug):
        raise httpx.ConnectError("down")

    monkeypatch.setitem(ats._FETCHERS, "greenhouse", fake_gh)
    monkeypatch.setitem(ats._FETCHERS, "lever", boom)
    r = await ats.crawl_jobs_for_user_ats_boards(ats_user, max_stored=2)
    assert r["stored"] == 2  # cap honoured, erroring board did not crash the crawl


@pytest.mark.anyio
async def test_ats_crawl_without_boards_is_noop(mongo_db):
    res = await mongo_db.users.insert_one({"email": "tester@example.com"})
    r = await ats.crawl_jobs_for_user_ats_boards({"_id": res.inserted_id})
    assert r == {"found": 0, "stored": 0, "skipped": 0, "boards": 0, "errors": []}
