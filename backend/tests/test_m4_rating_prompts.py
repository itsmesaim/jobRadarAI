"""Batch M4: what the rating, the packs and the chat are told, and what they may drop."""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId

from config import settings
from services import calibration, claim_check, keyword_coverage, limits, rating
from services.jd_text import JD_PROMPT_CHARS
from tests import redteam_fake as rt
from tests.test_main_app import real_app  # noqa: F401
from tests.test_refunds import client  # noqa: F401

pytestmark = pytest.mark.anyio

CV = {
    "name": "Riley Tester",
    "summary": "Python developer.",
    "skills": [{"category": "Backend", "items": ["Python", "FastAPI"]}],
    "experience": [
        {
            "title": "Engineer",
            "company": "Acme",
            "start": "2021",
            "end": "Present",
            "bullets": ["Built REST APIs in Python."],
        }
    ],
}
JD = "Backend Developer. Required: Python, FastAPI. You will build billing APIs. " * 6


def fit_jd(text):
    from services import jd_text

    return jd_text.fit_jd(text)


def good(score=7, **more):
    return rating.JobRating(
        **{
            "score": score,
            "matched_strengths": ["Python"],
            "gaps": [],
            "verdict": "Good fit for billing APIs in Python.",
            "auto_reject": False,
            **more,
        }
    )


@pytest.fixture
async def someone(mongo_db, monkeypatch):
    """A stored user with a CV, and a fake model that always gives a 7."""
    rt.install(monkeypatch)
    rt.Fake.reply = staticmethod(lambda schema, s, h: good())
    user = {
        "_id": ObjectId(),
        "email": "r@example.com",
        "cv": {"structured": CV, "uploaded_at": datetime.now(timezone.utc)},
    }
    await mongo_db.users.insert_one(user)
    return user


async def add_job(db, user, n=1, **more):
    job = {
        "_id": ObjectId(),
        "crawled_by": str(user["_id"]),
        "url_hash": f"h{n}",
        "title": f"Backend Developer {n}",
        "company": "Globex",
        "full_text": JD,
        "crawled_at": datetime.now(timezone.utc),
        **more,
    }
    await db.jobs.insert_one(job)
    return job


# ── #74: a long post keeps its end and its requirements ────────────────────

FILLER = "We are a friendly company with nice offices and a long history. " * 120
END = "You must hold a current forklift licence."


def test_a_post_that_fits_is_not_touched():
    assert fit_jd(JD) == JD and fit_jd(None) == ""
    assert fit_jd("x" * JD_PROMPT_CHARS) == "x" * JD_PROMPT_CHARS


async def test_every_reader_of_a_long_post_sees_its_end(someone, mongo_db):
    long_post = f"{JD}\n{FILLER * 3}\n{END}"
    job = await add_job(mongo_db, someone, full_text=long_post)
    await rating.rate_job_for_user(job, someone)
    assert END in rt.PROMPTS[-1][1]
    assert END in await rating.generate_job_brief(job, someone, {"score": 7})
    facts = claim_check.fact_sheet({"cv": {"structured": CV}}, job)
    assert END in str(facts)


# ── #79: a restart during scoring ──────────────────────────────────────────


async def test_a_restart_during_scoring_gives_the_old_score_back(someone, mongo_db):
    uid = str(someone["_id"])
    old = {"score": 8, "verdict": "Strong fit.", "gaps": [], "matched_strengths": []}
    scored = await add_job(mongo_db, someone, 1, ratings={uid: old})
    fresh = await add_job(mongo_db, someone, 2)
    at_work = asyncio.Event()

    async def killed(*a, **k):
        at_work.set()
        await asyncio.sleep(60)

    rt.Fake.ainvoke, real = killed, rt.Fake.ainvoke
    try:
        run = asyncio.create_task(
            rating.rate_all_jobs_for_user(someone, {"crawled_by": uid})
        )
        await asyncio.wait_for(at_work.wait(), 20)
        while (
            await mongo_db.jobs.count_documents(
                {f"ratings.{uid}.verdict": rating.RATING_IN_PROGRESS}
            )
            < 2
        ):
            await asyncio.sleep(0.02)
        frozen = await mongo_db.jobs.find({}).to_list(None)
        run.cancel()
        await asyncio.gather(run, return_exceptions=True)
    finally:
        rt.Fake.ainvoke = real
    # a killed process runs none of its clean-up: put the jobs back as they were then
    for doc in frozen:
        await mongo_db.jobs.replace_one({"_id": doc["_id"]}, doc)

    assert await rating.clear_cut_off_ratings(mongo_db) == 2
    after = {d["_id"]: d async for d in mongo_db.jobs.find({})}
    assert after[scored["_id"]]["ratings"][uid] == old
    assert uid not in after[fresh["_id"]].get("ratings", {})
    queue = await mongo_db.jobs.find(rating.unrated_jobs_filter(uid)).to_list(None)
    assert [j["_id"] for j in queue] == [fresh["_id"]]


async def test_start_up_frees_jobs_stuck_in_scoring(real_app):  # noqa: F811
    main, db, _ = real_app
    uid = ObjectId()
    await db.users.insert_one({"_id": uid, "email": "stuck@example.com"})
    await db.jobs.insert_one(
        {
            "crawled_by": str(uid),
            "url_hash": "stuck",
            "full_text": JD,
            "ratings": {str(uid): {"score": 0, "verdict": rating.RATING_IN_PROGRESS}},
        }
    )
    async with main.app.router.lifespan_context(main.app):
        job = await db.jobs.find_one({"url_hash": "stuck"})
    assert str(uid) not in job.get("ratings", {})


# ── #80: a gap that shares a word with a strength ──────────────────────────


@pytest.mark.parametrize(
    "strength, gap",
    [
        ("AWS deployments of Python services", "[Essential] AWS certification not evidenced"),
        ("AWS deployments of Python services", "[Essential] Kubernetes on AWS not evidenced"),
        ("AWS deployments of Python services", "[Essential] 5+ years Python required, candidate has 1"),
        ("3 years of Python", "[Essential] 5+ years of Python"),
    ],
)  # fmt: skip
def test_a_real_gap_survives_a_shared_word(strength, gap):
    assert rating._clean_rating_lists([strength], [gap], ["Python"])[1] == [gap]


def test_a_years_gap_survives_the_either_or_rule():
    gap = "[Essential] 8+ years of Java or Python"
    assert rating._clean_rating_lists([], [gap], ["Python"])[1] == [gap]


def test_a_gap_the_strengths_fully_answer_still_goes():
    gaps = rating._clean_rating_lists(
        ["Python services on AWS"], ["[Essential] AWS experience not evidenced"], []
    )[1]
    assert gaps == []


# ── #81: feedback belongs to the score it was given for ────────────────────

THEN = datetime(2026, 12, 1, tzinfo=timezone.utc)
LATER = THEN + timedelta(days=3)


async def test_feedback_is_saved_with_its_score(client, monkeypatch):  # noqa: F811
    from routes import jobs as jobs_routes

    c, db, user = client
    uid = str(user["_id"])

    async def same(text, *a, **k):
        return text

    async def nothing(*a, **k):
        return None

    monkeypatch.setattr(jobs_routes, "clean_candidate_text", same)
    monkeypatch.setattr(jobs_routes, "regenerate_calibration_notes", nothing)
    job = await add_job(
        db, user, ratings={uid: {"score": 8, "verdict": "Fit.", "rated_at": THEN}}
    )
    r = await c.post(
        f"/jobs/{job['_id']}/rating-feedback",
        json={"comment": "Score is too high for me.", "stars": 2},
    )
    assert r.status_code == 200
    await db.jobs.update_one({"_id": job["_id"]}, {"$set": {f"ratings.{uid}.score": 4}})
    (entry,) = await calibration._collect_feedback_entries(db, uid)
    assert entry["score"] == 8


@pytest.mark.parametrize("saved", [{"score": 8}, {}])
async def test_old_feedback_is_not_replayed_against_a_new_score(
    mongo_db, someone, saved
):
    uid = str(someone["_id"])
    await add_job(
        mongo_db,
        someone,
        ratings={uid: {"score": 4, "verdict": "Weak.", "rated_at": LATER}},
        rating_feedback={
            uid: {"comment": "Score is too high.", "created_at": THEN, **saved}
        },
    )
    entries = await calibration._collect_feedback_entries(mongo_db, uid)
    block = calibration._build_feedback_block(entries)
    assert "4/10" not in block and "too high" in block
    assert ("8/10" in block) == bool(saved)


def test_the_jobs_own_feedback_names_the_score_it_was_about():
    job = {"rating_feedback": {"me": {"comment": "", "stance": "high", "score": 8}}}
    assert "8/10" in rating._build_own_feedback_block(job, "me")


async def test_an_agreed_score_is_the_one_the_user_agreed_with(mongo_db, someone):
    uid = str(someone["_id"])
    vec = rating.get_embeddings().embed_query(JD)
    for n, stance in enumerate(("agreed", "high")):
        await add_job(
            mongo_db,
            someone,
            n,
            title=stance,
            jd_embedding=vec,
            ratings={uid: {"score": 4, "verdict": "New words.", "rated_at": LATER}},
            rating_feedback={
                uid: {"comment": "x", "stance": stance, "score": 8, "created_at": THEN}
            },
        )
    near = await rating._retrieve_similar_rated_jobs(
        someone, {"_id": str(ObjectId())}, vec
    )
    lines = {
        line.split(":")[0].strip("- "): line
        for line in rating._build_similar_jobs_block(near).splitlines()
        if line.startswith("  - ")
    }
    assert "8/10" in lines["agreed"] and "4/10" not in lines["agreed"]
    assert "New words" not in lines["agreed"]
    # scored again since: the score the complaint led to is the one to compare with
    assert "8/10 was TOO HIGH" in lines["high"] and "now 4/10" in lines["high"]


# ── #83: credits held by the jobs next to it ───────────────────────────────


async def test_bulk_scoring_waits_for_credits_in_use(someone, mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "credits_only", True)
    monkeypatch.setattr(rating, "RATING_CONCURRENCY", 4)
    monkeypatch.setattr(rating, "BUSY_POLL_SECONDS", 0.05, raising=False)
    one = settings.credit_tokens
    await mongo_db.users.update_one(
        {"_id": someone["_id"]},
        {"$set": {"admin_overrides": {"daily_token_limit": 2 * one, "monthly_token_limit": 2 * one}}},
    )  # fmt: skip

    async def cheap(*a, **k):  # every call costs far less than what is held for it
        await asyncio.sleep(0.05)
        return {"parsed": good(), "raw": None}

    monkeypatch.setattr(rt.Fake, "ainvoke", cheap)
    for n in range(6):
        await add_job(mongo_db, someone, n)
    done = await rating.rate_all_jobs_for_user(someone)
    assert done["rated"] == 6


async def test_bulk_scoring_gives_up_when_credits_stay_in_use(
    someone, mongo_db, monkeypatch
):
    monkeypatch.setattr(settings, "credits_only", True)
    monkeypatch.setattr(rating, "BUSY_POLL_SECONDS", 0.02, raising=False)
    monkeypatch.setattr(rating, "BUSY_WAIT_SECONDS", 0.1, raising=False)
    one = settings.credit_tokens
    await mongo_db.users.update_one(
        {"_id": someone["_id"]},
        {"$set": {"admin_overrides": {"daily_token_limit": one, "monthly_token_limit": one}}},
    )  # fmt: skip
    for n in range(3):
        await add_job(mongo_db, someone, n)
    async with limits.credit_hold(someone, "rating") as other:
        assert other.ok
        done = await asyncio.wait_for(rating.rate_all_jobs_for_user(someone), 20)
    assert done["rated"] == 0
    uid = str(someone["_id"])
    assert not await mongo_db.jobs.count_documents(
        {f"ratings.{uid}": {"$exists": True}}
    )


# ── #85: short names that are also words ───────────────────────────────────


@pytest.mark.parametrize(
    "skill, text",
    [
        ("Go", "Led go to market planning"),
        ("Go", "Owned the go-to-market plan"),
        ("Go", "go to our website to apply."),
        ("REST", "Trained the rest of the team"),
        ("R", "Ran R&D budget"),
        ("R", "Worked in R & D"),
        ("C", "Reported to C-level staff"),
        ("C", "Joined after the Series C round"),
        (".NET", "Raised net revenue"),
        ("Machine Learning", "Prepared 5 ml samples"),
        ("ML", "Prepared 5 ml samples"),
    ],
)
def test_an_ordinary_word_is_not_a_skill(skill, text):
    assert not keyword_coverage.skill_in_text(skill, text)
    assert not keyword_coverage.term_in_text(skill, text)
    assert not keyword_coverage.variant_spans(skill, text)
    c = keyword_coverage.coverage(
        [skill], cv_text=text, letter_text="", master_text=text
    )
    assert c["true_gaps"] == [skill]


@pytest.mark.parametrize(
    "skill, text",
    [
        ("Go", "Python, Go, R"),
        ("Go", "python, go, rust"),
        ("Go", "Moved services from Go to Rust"),
        ("Go", "Wrote services in go and Python"),
        ("Go", "Skilled in golang"),
        ("Go", "GO"),
        ("R", "Python, Go, R"),
        ("R", "Analysed trials in R."),
        ("C", "C, C++"),
        ("C", "Firmware in C for meters"),
        ("REST", "Built a REST API"),
        ("REST", "built rest apis"),
        ("REST", "GraphQL, REST"),
        (".NET", "Built with .NET and C#"),
        (".NET", "asp.net services"),
        (".NET", "c#, .net"),
        ("Machine Learning", "Built ML models"),
        ("Machine Learning", "trained ml models"),
        ("Machine Learning", "Shipped 5 ML models"),
        ("SQL", "MySQL"),
    ],
)
def test_a_real_short_skill_still_counts(skill, text):
    assert keyword_coverage.skill_in_text(skill, text)


# ── P13: today's date ──────────────────────────────────────────────────────


async def test_the_rating_is_told_todays_date(someone, mongo_db):
    from services.user_time import user_today

    job = await add_job(mongo_db, someone)
    await rating.rate_job_for_user(job, someone)
    assert f"Today is {user_today(someone).isoformat()}" in rt.PROMPTS[-1][1]
