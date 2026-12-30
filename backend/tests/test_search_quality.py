"""The real place of a job, the user's level,
old-job counts and what counts as relevant."""

# ruff: noqa: F811 (the imported "key" fixture)
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from config import settings
from core import rate_limit
from deps import get_current_user
from routes import crawler, jobs, users
from services import jsearch_crawler as js
from services import rating
from services.job_filters import level_hidden_query, years_asked
from services.job_match import is_relevant_job
from services.markets import location_ok
from tests.test_jsearch_search import FakeJSearch, _job, _user, key  # noqa: F401


def _card(country, active=True, cities=()):
    return {"country": country, "active": active, "cities": list(cities)}


KUWAIT = {
    "markets": [_card("Kuwait"), _card("India", False), _card("United States", False)]
}
WITH_REMOTE = {"markets": [*KUWAIT["markets"], _card("Remote")]}


# ── Where a job really is ─────────────────────────────────────────


@pytest.mark.parametrize(
    "where",
    ["Bengaluru, India", "New York, United States", "Austin, TX", "Cairo, Egypt"],
)
def test_a_switched_off_or_unlisted_country_never_matches(where):
    assert not location_ok(KUWAIT, where)
    assert not location_ok(WITH_REMOTE, where)


def test_an_enabled_country_matches():
    assert location_ok(KUWAIT, "Kuwait City, Kuwait")
    assert location_ok(KUWAIT, "Salmiya", country="Kuwait")


def test_missing_and_remote_locations():
    assert not location_ok(KUWAIT, "")  # cannot be checked
    assert location_ok(WITH_REMOTE, "")
    assert not location_ok(KUWAIT, "Remote")
    assert location_ok(WITH_REMOTE, "Remote")
    assert location_ok(KUWAIT, "Remote - Kuwait")  # an enabled country
    assert not location_ok(WITH_REMOTE, "Remote - India")  # switched off
    assert not location_ok(WITH_REMOTE, "Remote, US")
    assert not location_ok(WITH_REMOTE, "Anywhere", country="India", remote=True)
    assert location_ok(WITH_REMOTE, "Anywhere")


def test_every_card_off_matches_nothing():
    assert not location_ok({"markets": [_card("India", False)]}, "Pune, India")


@pytest.mark.anyio
async def test_jsearch_adds_only_jobs_that_are_really_in_an_enabled_country(
    mongo_db, monkeypatch, key
):
    user = await _user(mongo_db, markets=KUWAIT["markets"])
    FakeJSearch(
        monkeypatch,
        jobs=[
            _job(1, job_city="Salmiya", job_country="KW"),
            _job(2, job_city="Bengaluru", job_country="IN"),
            _job(3, job_city=None, job_country=None, job_location="New York, NY"),
            _job(4, job_city=None, job_country=None),
        ],
    )
    out = await js.crawl_jobs_for_user_jsearch(user)
    stored = await mongo_db.jobs.find().to_list(None)
    assert out["stored"] == 1 and [j["title"] for j in stored] == ["Backend Engineer 1"]


@pytest.mark.anyio
async def test_a_job_is_saved_under_its_real_country_not_the_searched_one(
    mongo_db, monkeypatch, key
):
    user = await _user(mongo_db, markets=[_card("Kuwait"), _card("India")])
    # The first search is Kuwait's, and it returns an Indian job.
    FakeJSearch(monkeypatch, jobs=[_job(1, job_city="Pune", job_country="IN")])
    await js.crawl_jobs_for_user_jsearch(user)
    assert (await mongo_db.jobs.find_one())["search_location"] == "India"


@pytest.mark.anyio
async def test_jsearch_counts_jobs_that_were_already_old(mongo_db, monkeypatch, key):
    old = (datetime.now(timezone.utc) - timedelta(days=25)).isoformat()
    monkeypatch.setattr(settings, "max_job_age_days", 60)
    user = await _user(mongo_db, job_old_days=20)
    FakeJSearch(monkeypatch, jobs=[_job(1, job_posted_at_datetime_utc=old), _job(2)])
    out = await js.crawl_jobs_for_user_jsearch(user)
    assert (out["stored"], out["new_old"]) == (2, 1)


# ── The user's level ──────────────────────────────────────────────


def _hidden(level, title, **user):
    import re

    query = level_hidden_query({"_id": ObjectId(), "experience_level": level, **user})
    if not query:
        return False
    above, junior = query["title"]["$regex"], query["$nor"][-3]["title"]["$regex"]
    return bool(re.search(above, title, re.I)) and not re.search(junior, title, re.I)


@pytest.mark.parametrize(
    "title",
    [
        "Senior Software Engineer",
        "Sr. Developer",
        "Lead Backend Engineer",
        "Tech Lead",
        "Principal Engineer",
        "Staff Software Engineer",
        "VP, Software Engineer",
        "Vice President Engineering",
        "Director of Engineering",
        "Head of Data",
        "Chief Technology Officer",
        "Solutions Architect",
        "Engineering Manager",
    ],
)
def test_titles_above_a_junior(title):
    assert _hidden("junior", title)


@pytest.mark.parametrize(
    "title",
    [
        "Junior Developer",
        "Graduate Software Engineer",
        "Graduate Programme Manager",
        "Software Engineering Intern",
        "Entry Level Developer (Senior team)",
        "Trainee Lead Developer",
        "Software Engineer",
        "Member of Technical Staff",
        "Staff Nurse",
        "Staff Accountant",
        "Lead Generation Specialist",
        "Senior Care Assistant",
        "Executive Assistant to the CEO",
    ],
)
def test_titles_a_junior_keeps(title):
    assert not _hidden("junior", title)


def test_each_level_hides_only_what_is_clearly_above_it():
    assert not _hidden("mid", "Senior Developer")
    assert not _hidden("mid", "Account Manager")
    assert _hidden("mid", "Principal Engineer")
    assert not _hidden("senior", "Lead Engineer")
    assert _hidden("senior", "VP of Engineering")
    assert not _hidden("", "VP of Engineering")  # never chose a level
    # A word that is part of the user's own job is not a seniority.
    assert not _hidden("junior", "Project Manager", primary_role="Project Manager")


@pytest.mark.parametrize(
    "level,text,years",
    [
        ("junior", "You have 5+ years of experience with Python.", 5),
        ("junior", "Experience: 3-5 years in backend work.", 3),
        ("junior", "1-2 years experience welcome.", None),
        ("junior", "We have 20 years of experience in logistics.", None),
        ("junior", "Founded 12 years ago.", None),
        ("mid", "Minimum 5 years experience.", None),
        ("mid", "8+ years of professional experience.", 8),
        ("senior", "10+ years experience.", None),
    ],
)
def test_more_years_than_the_level_is_only_a_mark(level, text, years):
    assert years_asked({"experience_level": level}, text) == years


async def _junior(db, **over):
    uid = ObjectId()
    await db.users.insert_one(
        {"_id": uid, "email": "j@example.com", "experience_level": "junior", **over}
    )
    return str(uid)


def _doc(uid, title, **over):
    return {
        "crawled_by": uid,
        "title": title,
        "company": title,
        "url": f"https://x.test/{ObjectId()}",
        "url_hash": str(ObjectId()),
        "full_text": "Python and FastAPI. 5+ years of experience. " * 8,
        "source": "jsearch",
        "crawled_at": datetime.now(timezone.utc),
        "posted_at": datetime.now(timezone.utc),
        "ratings": {},
        **over,
    }


@pytest.fixture
async def api(mongo_db):
    rate_limit._hits.clear()
    uid = await _junior(mongo_db)
    await mongo_db.jobs.insert_many(
        [
            _doc(uid, "Backend Engineer"),
            _doc(uid, "Senior Engineer"),
            _doc(uid, "Senior Saved", **{f"status_{uid}": "SAVED"}),
            _doc(uid, "Senior Applied", **{f"status_{uid}": "APPLIED"}),
            _doc(
                uid,
                "Senior Unsaved",
                **{f"status_at_{uid}": datetime.now(timezone.utc)},
            ),
            _doc(uid, "Senior By Hand", source="manual"),
        ]
    )

    async def current():
        return await mongo_db.users.find_one({"_id": ObjectId(uid)})

    app = FastAPI()
    for router in (jobs.router, crawler.router, users.router):
        app.include_router(router)
    app.dependency_overrides[get_current_user] = current
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as c:
        yield c, mongo_db, uid, current


KEPT = {
    "Backend Engineer",
    "Senior Saved",
    "Senior Applied",
    "Senior Unsaved",
    "Senior By Hand",
}


async def _titles(c, **params):
    r = await c.get("/jobs", params=params)
    assert r.status_code == 200, r.text
    return {j["title"] for j in r.json()["jobs"]}, r.json()


@pytest.mark.anyio
async def test_senior_titles_go_to_the_filtered_list_and_come_back(api):
    c, db, uid, _ = api
    shown, body = await _titles(c, age="all")
    assert shown == KEPT
    assert (body["filtered_total"], body["account_total"]) == (1, 5)
    assert (await _titles(c, kanban=True))[0] == KEPT
    status = (await c.get("/crawler/status")).json()
    assert (status["active_count"], status["my_jobs"]) == (4, 5)  # one applied

    hidden, body = await _titles(c, age="filtered")
    assert hidden == {"Senior Engineer"} and body["total"] == 1
    job_id = body["jobs"][0]["id"]
    assert (await c.post(f"/jobs/{job_id}/unhide")).status_code == 200
    assert "Senior Engineer" in (await _titles(c))[0]
    assert (await _titles(c, age="filtered"))[0] == set()
    assert await db.jobs.count_documents({}) == 6  # nothing deleted


@pytest.mark.anyio
async def test_a_job_that_asks_for_more_years_stays_with_a_mark(api):
    c, *_ = api
    _, body = await _titles(c)
    job = next(j for j in body["jobs"] if j["title"] == "Backend Engineer")
    assert job["years_asked"] == 5


@pytest.mark.anyio
async def test_level_hidden_jobs_are_never_scored_or_emailed(api):
    from services.job_reminders import get_high_score_unapplied_jobs

    c, db, uid, current = api
    queued = {
        (await db.jobs.find_one({"_id": j["_id"]}))["title"]
        for j in await rating.rateable_jobs(db, await current())
    }
    assert "Senior Engineer" not in queued and "Backend Engineer" in queued
    await db.jobs.update_many({}, {"$set": {f"ratings.{uid}": {"score": 9}}})
    mailed = {j["title"] for j in await get_high_score_unapplied_jobs(uid, min_score=8)}
    assert "Senior Engineer" not in mailed and "Backend Engineer" in mailed


@pytest.mark.anyio
async def test_auto_scoring_can_be_turned_off(api, monkeypatch):
    c, db, uid, _ = api
    ran = []

    async def fake(*a, **k):
        ran.append(k)

    monkeypatch.setattr(jobs, "rate_all_jobs_for_user", fake)
    prefs = (await c.get("/users/preferences")).json()
    assert prefs["auto_score"] is True
    r = await c.patch("/users/preferences", json={**prefs, "auto_score": False})
    assert r.status_code == 200, r.text
    assert (await c.get("/users/preferences")).json()["auto_score"] is False
    r = await c.post("/jobs/rate-all", params={"auto": True})
    assert r.json()["queued"] == 0 and ran == []
    r = await c.post("/jobs/rate-all")  # the button still works
    assert r.json()["queued"] > 0 and len(ran) == 1


@pytest.mark.anyio
async def test_the_search_answer_has_the_old_and_hidden_counts(api, monkeypatch):
    c, db, uid, _ = api

    async def crawl(user, **kw):
        await db.jobs.insert_one(_doc(uid, "Principal Engineer"))
        return {"found": 1, "stored": 1, "skipped": 0, "errors": [], "new_old": 2}

    async def nothing(user, **kw):
        return {"found": 0, "stored": 0, "skipped": 0, "errors": [], "new_old": 1}

    monkeypatch.setattr(crawler, "crawl_jobs_for_user_jsearch", crawl)
    monkeypatch.setattr(crawler, "crawl_jobs_for_user_jooble", nothing)
    monkeypatch.setattr(crawler, "crawl_jobs_for_user_ats_boards", nothing)
    r = await c.post("/crawler/search")
    assert r.status_code == 200, r.text
    assert (r.json()["new_old"], r.json()["new_hidden"]) == (3, 1)


# ── Relevance ────────────────────────────────────────────────────

FULL_STACK = {
    "primary_role": "Full Stack Developer",
    "key_skills": ["React", "Node.js", "Python"],
}
CARE = "A full-time care role. Full training given. " * 5
NO_SKILLS = "Join our friendly team. Great benefits and a modern office. " * 5
TWO_SKILLS = "You will write Python and React for our customers. " * 5


@pytest.mark.parametrize(
    "role,title,text",
    [
        ("Full Stack Developer", "Care Assistant", CARE),
        ("Full Stack Developer", "Sales Executive", TWO_SKILLS),
        ("Full Stack Developer", "Account Manager", TWO_SKILLS),
        ("Full Stack Developer", "Mechanical Engineer", TWO_SKILLS),
        ("Full Stack Developer", "Java Developer", TWO_SKILLS),
        ("Full Stack Developer", "Platform Engineer", "Some Python. " * 30),
        ("Data Analyst", "Sales Representative", "SQL and Excel. " * 30),
    ],
)
def test_unrelated_jobs_fail(role, title, text):
    user = {
        "primary_role": role,
        "key_skills": ["React", "Node.js", "Python", "SQL", "Excel"],
    }
    if title == "Java Developer":
        user["key_skills"] = ["React", "Node.js", "Python"]
    assert not is_relevant_job(title, text, user)


@pytest.mark.parametrize(
    "title",
    [
        "Full Stack Developer",  # the text never repeats it
        "Full-Stack Engineer II",
        "Software Engineer",
        "Graduate Software Engineer",
        "Junior Web Developer",
        "Software Developer - Graduate Programme 2026",
        "Software Engineer II, Payments",
        "Associate Software Development Engineer",
        "Application Developer",
        "React Developer",
        "Frontend Engineer (React)",
    ],
)
def test_real_titles_pass_without_any_skill_in_the_text(title):
    assert is_relevant_job(title, NO_SKILLS, FULL_STACK)


@pytest.mark.parametrize(
    "role,title",
    [
        ("Full Stack Developer", "Platform Engineer"),
        ("Full Stack Developer", "AI Engineer"),
        ("Data Analyst", "Reporting Analyst"),
        ("Care Nurse", "Staff Nurse"),
    ],
)
def test_close_titles_pass_when_the_text_names_two_skills(role, title):
    user = {"primary_role": role, "key_skills": ["Python", "React"]}
    assert is_relevant_job(title, TWO_SKILLS, user)
    assert not is_relevant_job(title, NO_SKILLS, user)


@pytest.mark.parametrize(
    "title",
    [
        "Software Engineer II, Payments",
        "Graduate Software Engineer",
        "Software Developer - 2026",
    ],
)
def test_a_plain_software_title_passes_for_a_backend_developer(title):
    assert is_relevant_job(
        title, NO_SKILLS, {"primary_role": "Backend Developer"} | {"key_skills": ["Go"]}
    )


# ── "Remote" that names a place ─────────────────────────────────────────────

IRELAND = {"markets": [_card("Ireland"), _card("Remote"), _card("India", False)]}


@pytest.mark.parametrize(
    "where",
    [
        "Remote - Brazil",
        "Remote - US",
        "Remote, USA",
        "US Remote",
        "Remote (United Kingdom)",
        "Remote - India",
        "Remote - LATAM",
        "Remote, APAC",
        "North America (Remote)",
        "Remote - Austin, TX",
        "Remote, Bengaluru",
        "Anywhere in the US",
    ],
)
def test_remote_naming_a_place_that_is_not_enabled_is_refused(where):
    assert not location_ok(IRELAND, where)


@pytest.mark.parametrize(
    "where",
    [
        "Remote - Ireland",
        "Remote - Europe",
        "Remote, EU",
        "Remote (EMEA)",
        "Remote - US or Ireland",
        "Remote",
        "Fully remote",
        "Worldwide",
        "Anywhere",
        "Remote - Anywhere in the world",
        "Global",
    ],
)
def test_remote_in_an_enabled_place_or_nowhere_in_particular_passes(where):
    assert location_ok(IRELAND, where)


def test_the_remote_card_alone_takes_no_named_country():
    only = {"markets": [_card("Remote")]}
    assert location_ok(only, "Anywhere") and location_ok(only, "Remote")
    assert not location_ok(only, "Remote - Europe")
    assert not location_ok(only, "Remote - Brazil")


def test_the_sources_country_counts_as_naming_one():
    assert not location_ok(IRELAND, "Remote, BR", country="Brazil", remote=True)
    assert not location_ok(IRELAND, "Sao Paulo, BR", country="Brazil", remote=True)
    assert not location_ok(IRELAND, "Anywhere", country="India", remote=True)


@pytest.mark.parametrize("where", ["Remote", "Anywhere"])
def test_a_place_less_job_needs_the_reported_country_enabled(where):
    assert not location_ok(IRELAND, where, country="United States", remote=True)
    assert location_ok(IRELAND, where, country="Ireland", remote=True)
    assert location_ok(IRELAND, where, remote=True)  # no country reported


@pytest.mark.parametrize(
    "where", ["Remote - Porto", "Porto (Remote)", "Remote, Krakow", "Remote - بورتو"]
)
def test_remote_from_a_town_we_do_not_know_is_refused(where):
    """It names a place, and nothing says the place is in an enabled country."""
    assert not location_ok(IRELAND, where)
    assert not location_ok({"markets": [_card("Remote")]}, where)


def test_an_unknown_town_is_fine_when_the_source_names_an_enabled_country():
    assert location_ok(IRELAND, "Remote - Leixlip", country="Ireland")
    assert location_ok(IRELAND, "Leixlip", country="Ireland", remote=True)


@pytest.mark.parametrize(
    "where",
    [
        "100% Remote",
        "Remote (Full-time)",
        "Remote-first",
        "Remote - Work from home",
        "Hybrid / Remote",
        "Remote, CET +/- 2 hours",
        "Remote position, flexible location",
    ],
)
def test_remote_with_words_that_are_no_place_passes(where):
    assert location_ok(IRELAND, where)


# ── a MERN search and other stacks ──────────────────────────────────────────

MERN = {"primary_role": "MERN Stack Developer", "key_skills": ["React", "Node.js"]}
JAVA_AND_REACT = "Java and Spring services with a React front end. " * 6


@pytest.mark.parametrize(
    "title,text",
    [
        ("Java Full Stack Developer", NO_SKILLS),
        ("Full Stack Developer (.NET)", NO_SKILLS),
        ("Java Backend Developer", JAVA_AND_REACT),
        ("Senior .NET Software Engineer", TWO_SKILLS),
        ("C# Backend Engineer", NO_SKILLS),
        ("ASP.NET Web Developer", NO_SKILLS),
        ("Software Engineer, Java", NO_SKILLS),
    ],
)
def test_a_mern_search_leaves_out_java_and_dotnet_jobs(title, text):
    assert not is_relevant_job(title, text, MERN)
    second = {
        **MERN,
        "primary_role": "Full Stack Developer",
        "secondary_roles": ["MERN Developer"],
    }
    assert not is_relevant_job(title, text, second)


@pytest.mark.parametrize(
    "title,text",
    [
        ("Full Stack Developer (Java / React)", NO_SKILLS),
        ("Full Stack Engineer - Node.js, .NET", NO_SKILLS),
        (
            "Java Full Stack Developer",
            JAVA_AND_REACT,
        ),  # full stack, and React in the text
        ("JavaScript Full Stack Developer", NO_SKILLS),
        ("Full Stack Developer", JAVA_AND_REACT),
        ("Backend Engineer", NO_SKILLS),
    ],
)
def test_a_mern_search_keeps_full_stack_jobs_with_node_or_react(title, text):
    assert is_relevant_job(title, text, MERN)


def test_a_mern_developer_who_lists_java_still_gets_java_jobs():
    user = {**MERN, "key_skills": ["React", "Java"]}
    assert is_relevant_job("Java Full Stack Developer", NO_SKILLS, user)
    assert not is_relevant_job(".NET Full Stack Developer", NO_SKILLS, user)
    user = {**MERN, "secondary_roles": ["Java Developer"]}
    assert is_relevant_job("Java Backend Developer", NO_SKILLS, user)


def test_other_searches_are_not_touched_by_the_mern_rule():
    assert is_relevant_job("Java Full Stack Developer", NO_SKILLS, FULL_STACK)


@pytest.mark.anyio
async def test_company_boards_use_the_mern_rule_too(mongo_db, monkeypatch):
    from services import ats_boards_crawler as ats

    listings = [
        {"title": t, "url": f"https://b.test/{i}", "company": "Acme", "source": "lever",
         "location": "Dublin, Ireland", "full_text": f"{text} job {i}", "snippet": ""}
        for i, (t, text) in enumerate(
            [("Java Full Stack Developer", TWO_SKILLS.replace("React", "Spring")),
             (".NET Backend Engineer", TWO_SKILLS), ("Backend Engineer", TWO_SKILLS)])
    ]  # fmt: skip

    async def load(*a, **k):
        return listings

    monkeypatch.setattr(ats, "_board_listings", load)
    user = {**MERN, "key_skills": ["React", "Python"], "markets": [_card("Ireland")],
            "ats_boards": ["lever:acme"]}  # fmt: skip
    res = await mongo_db.users.insert_one(user)
    await ats.crawl_jobs_for_user_ats_boards({**user, "_id": res.inserted_id})
    assert await mongo_db.jobs.distinct("title") == ["Backend Engineer"]


# ── other roles find their own titles ───────────────────────────────────────

OWN_TITLES = [
    ("Frontend Developer", ["Frontend Developer", "Front End Engineer", "UI Developer", "UI Engineer"]),
    ("React Developer", ["React Developer", "Frontend Developer", "Front End Engineer", "UI Developer"]),
    ("MERN Developer", ["MERN Developer", "Node.js Developer", "Node Developer", "Backend Engineer", "Full Stack Developer", "Frontend Developer"]),
    ("MERN Stack Developer", ["MERN Developer", "Node.js Developer", "Backend Engineer"]),
    ("AI Engineer", ["AI Engineer", "Machine Learning Engineer", "ML Engineer", "GenAI Developer", "Generative AI Engineer", "LLM Engineer", "AI/ML Engineer"]),
    ("Machine Learning Engineer", ["AI Engineer", "ML Engineer"]),
    ("Nurse", ["Nurse", "Staff Nurse", "Registered Nurse"]),
    ("Registered Nurse", ["Registered Nurse", "Staff Nurse", "Nurse"]),
    ("Marketing Executive", ["Marketing Executive", "Digital Marketing Executive", "Sales and Marketing Executive"]),
    ("Data Analyst", ["Data Analyst", "Business Data Analyst", "Marketing Data Analyst", "Customer Data Analyst"]),
    ("Accountant", ["Accountant", "Management Accountant", "Sales Accountant", "Staff Accountant"]),
]  # fmt: skip


@pytest.mark.parametrize(
    "role,title", [(role, t) for role, titles in OWN_TITLES for t in titles]
)
def test_each_role_finds_its_own_titles(role, title):
    assert is_relevant_job(title, NO_SKILLS, {"primary_role": role})


@pytest.mark.parametrize(
    "role,title",
    [
        ("Frontend Developer", "UI/UX Designer"),
        ("Frontend Developer", "Backend Engineer"),
        ("AI Engineer", "Data Scientist"),
        ("AI Engineer", "AI Sales Engineer"),
        ("Nurse", "Nurse Manager"),
        ("Nurse", "Nurse Recruiter"),
        ("Marketing Executive", "Marketing Manager"),
        ("Marketing Executive", "Sales Executive"),
        ("Data Analyst", "Data Engineer"),
        ("Data Analyst", "Business Analyst"),
        ("Accountant", "Finance Manager"),
        ("Software Engineer", "Sales Software Engineer"),
    ],
)
def test_each_role_still_rejects_other_jobs(role, title):
    assert not is_relevant_job(title, NO_SKILLS, {"primary_role": role})


# ── the dashboard says how many the last search scored ──────────────────────


@pytest.mark.parametrize(
    "outcome,expected",
    [
        ({"rated": 3, "errors": 1}, {"scored": 3, "failed": False}),
        ({"rated": 0}, {"scored": 0, "failed": False}),
        ({"rated": 0, "errors": 2}, {"scored": 0, "failed": True}),
        ({"rated": 0, "error": "Token cap"}, {"scored": 0, "failed": True}),
        (RuntimeError("boom"), {"scored": 0, "failed": True}),
    ],
)
@pytest.mark.anyio
async def test_status_reports_what_the_last_search_scored(
    api, monkeypatch, outcome, expected
):
    c, db, uid, current = api

    async def fake(*args):
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(rating, "_rate_all", fake)

    async def run(top_n):
        try:
            await rating.rate_all_jobs_for_user(await current(), top_n=top_n)
        except RuntimeError:
            pass

    async def search_now():
        now = datetime.now(timezone.utc)
        await db.users.update_one(
            {"_id": ObjectId(uid)}, {"$set": {"last_crawl_at": now}}
        )

    async def reported():
        return (await c.get("/crawler/status")).json()["last_search_scoring"]

    await search_now()
    assert await reported() is None
    await run(5)
    assert await reported() == expected
    await search_now()  # a newer search has not been scored yet
    assert await reported() is None
    await run(None)  # "Score the rest" is not the search's own run
    assert await reported() is None
