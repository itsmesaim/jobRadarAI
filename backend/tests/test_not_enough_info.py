"""A job post with nothing to judge gets no score. It is not a bad fit and not "unrated"."""

import pytest

from routes import jobs as job_routes
from services import calibration, job_chat, rating, text_cleanup, work_rights
from services import llm as llm_mod
from tests.test_model_selection_verify import (  # noqa: F401 (db and world are fixtures)
    CALLS,
    JD,
    Fake,
    db,
    new_user,
    world,
)

SHORT = "Great team. Apply now."
STUB = "Job title: Dev\nCompany: Acme\nSource listing: LinkedIn " + "x " * 400


@pytest.fixture
def vague(monkeypatch):
    """The model says the post has nothing to judge, but still fills in a score."""
    real = Fake.ainvoke

    async def ainvoke(self, messages, **kw):
        out = await real(self, messages, **kw)
        if self.schema and self.schema.__name__ == "JobRating":
            out["parsed"] = self.schema(
                score=0,
                matched_strengths=["Python"],
                gaps=["[Essential] a", "[Essential] b"],
                verdict="Vague post.",
                auto_reject=True,
                insufficient_info=True,
            )
        return out

    monkeypatch.setattr(Fake, "ainvoke", ainvoke)


async def add_job(db, user, text=JD, **rating_doc):
    uid = str(user["_id"])
    job = {"crawled_by": uid, "title": "Dev", "company": "Acme", "full_text": text}
    if rating_doc:
        job["ratings"] = {uid: rating_doc}
    job["_id"] = (await db.jobs.insert_one(job)).inserted_id
    return job


@pytest.mark.anyio
async def test_model_says_not_enough_info(db, vague, monkeypatch):
    # Work rights caps a score at 2; there is no score here to cap.
    monkeypatch.setattr(
        work_rights, "apply", lambda r, *a: {**r, "score": min(r["score"] or 0, 2)}
    )
    r = await rating.rate_job_for_user({"full_text": JD}, await new_user(db))
    assert r["score"] is None and r["insufficient_info"] is True
    assert r["matched_strengths"] == r["gaps"] == [] and r["auto_reject"] is False
    assert r["verdict"].startswith("Not enough information")
    assert rating.is_billable_rating(r)  # the model was called
    assert CALLS


@pytest.mark.anyio
@pytest.mark.parametrize("text", [SHORT, STUB])
async def test_short_text_and_stub_are_free(db, text):
    r = await rating.rate_job_for_user({"full_text": text}, await new_user(db))
    assert r["score"] is None and r["insufficient_info"] is True
    assert not rating.is_billable_rating(r)
    assert not CALLS


def test_prompt_no_longer_asks_for_zero():
    assert "score 0" not in rating.RATING_SYSTEM_PROMPT
    assert "insufficient_info" in rating.RATING_SYSTEM_PROMPT


@pytest.mark.anyio
@pytest.mark.parametrize("text", [JD, SHORT, STUB])
async def test_bulk_scoring_never_takes_it_again(db, vague, text):
    user = await new_user(db)
    await add_job(db, user, text)
    await rating.rate_all_jobs_for_user(user)
    stored = (await db.jobs.find_one({}))["ratings"][str(user["_id"])]
    assert stored["score"] is None and stored["insufficient_info"] is True
    calls = len(CALLS)
    assert calls == (1 if text == JD else 0)
    # "Score the rest", auto-scoring and the scheduler all queue through this.
    assert await rating.rateable_jobs(db, user) == []
    await rating.rate_all_jobs_for_user(user)
    assert len(CALLS) == calls
    assert rating._should_skip_rating(await db.jobs.find_one({}), str(user["_id"]))


@pytest.mark.anyio
async def test_low_similarity_does_not_give_a_stub_a_score(db, monkeypatch):
    async def cv(user):
        return [1.0, 0.0]

    async def jd(*a, **k):
        return [0.0, 1.0]

    monkeypatch.setattr(rating, "_get_cv_embedding", cv)
    monkeypatch.setattr(rating, "_get_jd_embedding", jd)
    user = await new_user(db)
    await add_job(db, user, STUB)
    await rating.rate_all_jobs_for_user(user)
    assert (await db.jobs.find_one({}))["ratings"][str(user["_id"])]["score"] is None


NEW = {"score": None, "insufficient_info": True, "verdict": "Not enough information."}
# Stored before this change.
OLD = {"score": 0, "verdict": "JD text too short to rate accurately, open the job."}
ZERO = {"score": 0, "verdict": "No fit."}


@pytest.mark.anyio
@pytest.mark.parametrize("stored", [NEW, OLD])
async def test_list_shows_no_score(db, stored):
    user = await new_user(db)
    job = await add_job(db, user, **stored)
    out = job_routes._format_job(job, str(user["_id"]))
    assert out["score"] is None and out["insufficient_info"] is True
    zero = job_routes._format_job(await add_job(db, user, **ZERO), str(user["_id"]))
    assert zero["score"] == 0 and not zero["insufficient_info"]


@pytest.mark.anyio
async def test_filters(db):
    user = await new_user(db)
    uid = str(user["_id"])
    job = await add_job(db, user, **NEW)
    out = job_routes._format_job(job, uid)
    for which, shown in (("all", True), ("rated", False), ("unrated", False)):
        kw = dict(score_min=0, score_max=10, rating=which, status=None, source=None)
        assert job_routes._passes_job_filters(job, out, q=None, **kw) is shown, which
        query = job_routes._build_list_query(uid, q=None, exclude_terminal=False, **kw)
        assert await db.jobs.count_documents(query) == int(shown), which


def test_texts_that_quote_the_score_do_not_say_none_or_zero():
    brief = job_chat.build_rating_brief({"title": "Dev"}, NEW)
    assert "None/10" not in brief and "Not enough information" in brief
