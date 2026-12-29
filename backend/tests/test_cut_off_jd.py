# ruff: noqa: F811  (pytest fixtures imported from other test files)
"""#76: a cut-off preview must not get a score as if it were the whole job."""

import pytest
from bson import ObjectId

from services import rating
from tests.test_rating import USER, _job, _rating, llm  # noqa: F401
from tests.test_rescore_keeps_scores import board  # noqa: F401

# What a job aggregator hands out when the page itself could not be read.
SNIPPET = (
    "...We are looking for a Backend Engineer to join our payments team in Dublin. You will "
    "design REST APIs with Python and FastAPI, work closely with product and help us move to "
    "an event driven setup. The ideal candidate has shipped services to production and enjoys "
    "owning them from design to release, including..."
)
SHORT_BUT_WHOLE = (
    "Backend Engineer in Dublin. Required: Python, FastAPI, PostgreSQL. You will build the "
    "billing API, review pull requests and share the on call rota with three others. "
    "Hybrid, two days in the office. Apply with your CV."
)
CUT = [
    SNIPPET,
    SNIPPET[3:-3] + "\u2026",
    SNIPPET[3:-3] + " ... Read more",
    SNIPPET[3:-3] + " [...]",
]
WHOLE = [SHORT_BUT_WHOLE, "We run Python services for insurers. " * 60 + "And more..."]


@pytest.mark.anyio
@pytest.mark.parametrize("text", CUT)
async def test_a_cut_off_preview_gets_no_score_and_no_model_call(llm, text):
    llm.responses = [_rating(score=9)]
    r = await rating.rate_job_for_user({**_job(), "full_text": text}, USER)
    assert r["score"] is None and r["insufficient_info"], r
    assert "paste the full description" in r["verdict"]
    assert not rating.is_billable_rating(r) and llm.calls == []


@pytest.mark.anyio
@pytest.mark.parametrize("text", WHOLE)
async def test_a_whole_post_is_still_scored(llm, text):
    llm.responses = [_rating(score=8)]
    r = await rating.rate_job_for_user({**_job(), "full_text": text}, USER)
    assert r["score"] == 8


@pytest.mark.anyio
async def test_bulk_scoring_does_not_give_a_preview_a_cheap_low_score(
    board, monkeypatch
):
    c, model, seen, db, uid = board

    async def cv(*a, **k):
        return [1.0, 0.0]

    async def far(*a, **k):
        return [0.0, 1.0]  # no resemblance: the pre-filter would score it low

    monkeypatch.setattr(rating, "_get_cv_embedding", cv)
    monkeypatch.setattr(rating, "_get_jd_embedding", far)
    await db.jobs.update_many(
        {}, {"$set": {"full_text": SNIPPET}, "$unset": {f"ratings.{uid}": ""}}
    )
    assert (await c.post("/jobs/rate-all")).status_code == 200
    assert {score for score, _ in await seen()} == {None}
    assert model.calls == []


@pytest.mark.anyio
async def test_the_dry_run_only_counts(mongo_db):
    from scripts.batch3_dry_run import counts

    uid = ObjectId()
    two = [{"company": "Acme"}, {"company": " acme"}]
    await mongo_db.users.insert_one(
        {"_id": uid, "cv": {"structured": {"experience": two}}}
    )
    pack = {str(uid): {"content": {"tailored_experience": [{"company": "Acme"}]}}}
    await mongo_db.jobs.insert_many(
        [
            {"source": "lever", "apply_pack_cache": pack},
            {"source": "greenhouse", "full_text": "R&amp;D team"},
            {"full_text": SNIPPET, "ratings": {"u1": {"score": 9}, "u2": {}}},
        ]
    )
    before = await mongo_db.jobs.find().to_list(None)
    got = await counts(mongo_db)
    assert got["#4 of them missing a job (rebuild the pack)"] == 1
    assert got["#53 of them with leftover &...; codes"] == 1
    assert got["#76 scores given to cut-off text"] == 1
    assert await mongo_db.jobs.find().to_list(None) == before
