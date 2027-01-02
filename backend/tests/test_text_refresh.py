# ruff: noqa: F811  (pytest fixtures imported from other test files)
"""#77 and the two follow-ups: a job's text is replaced, or scored again unchanged.
Everything is read back through the API the job page uses."""

import pytest

from services import jd_text, rating
from tests.test_rescore_keeps_scores import OLD, _new, board  # noqa: F401

STUB = "Backend role in Dublin. Great team, apply now. " * 3  # under 200 characters
FULL = "Required: Python, FastAPI, MongoDB. You own services end to end. " * 20
UNSURE = "Not enough information to judge"


async def _one(db, uid, **fields):
    """Leave one job on the board, with these fields."""
    job = await db.jobs.find_one({})
    await db.jobs.delete_many({"_id": {"$ne": job["_id"]}})
    update = {"$set": {"url": "https://x/1", **fields}}
    await db.jobs.update_one({"_id": job["_id"]}, update)
    return job["_id"]


@pytest.fixture
def fetched(monkeypatch):
    async def full(url):
        return {"text": FULL, "guess_text": FULL}

    monkeypatch.setattr(jd_text, "enrich_jd_from_url", full)


async def _refresh(c, jid, how):
    if how == "paste":
        r = await c.post(f"/jobs/{jid}/description", json={"jd_text": FULL})
        assert r.status_code == 200, r.text
    else:
        path = "brief" if how == "brief" else "apply-pack?confirm_low_score=true"
        r = await c.get(f"/jobs/{jid}/{path}")
        assert r.status_code == 409, r.text
        return r.json()["detail"]


@pytest.mark.anyio
@pytest.mark.parametrize("how", ["paste", "brief", "pack"])
async def test_new_text_is_not_judged_by_the_old_embedding(
    board, fetched, monkeypatch, how
):
    c, llm, _, db, uid = board

    async def cv(*a, **k):
        return [1.0, 0.0]

    async def jd(job, *a, **k):  # the stored vector, else one from the text now
        return job.get("jd_embedding") or [1.0, 0.0]

    monkeypatch.setattr(rating, "_get_cv_embedding", cv)
    monkeypatch.setattr(rating, "_get_jd_embedding", jd)
    jid = await _one(
        db,
        uid,
        full_text=STUB,
        jd_embedding=[0.0, 1.0],  # made from the stub: nothing like the CV
        jd_chunks=[{"text": STUB, "embedding": [0.0, 1.0]}],
        ratings={uid: rating._not_enough_info(rating.TOO_SHORT_VERDICT)},
    )
    await _refresh(c, jid, how)
    doc = await db.jobs.find_one({"_id": jid})
    assert "jd_embedding" not in doc and "jd_chunks" not in doc

    llm.responses = [_new()]
    assert (await c.post("/jobs/rate-all")).status_code == 200
    body = (await c.get(f"/jobs/{jid}")).json()
    assert (body["score"], body["verdict"]) == (7, "Good fit.")


@pytest.mark.anyio
@pytest.mark.parametrize("how", ["brief", "pack"])
async def test_refreshing_a_thin_job_keeps_its_score(board, fetched, how):
    c, llm, _, db, uid = board
    jid = await _one(db, uid, full_text=STUB)
    detail = await _refresh(c, jid, how)
    assert "old score is kept" in detail
    body = (await c.get(f"/jobs/{jid}")).json()
    assert (body["score"], body["full_text"]) == (8, FULL)
    if how == "brief":  # the second click gives what was asked for
        r = await c.get(f"/jobs/{jid}/brief")
        assert r.status_code == 200 and FULL[:60] in r.json()["brief"]


def _unsure():
    return _new().model_copy(update={"insufficient_info": True})


async def _rescore(c, jid, how):
    if how == "one":
        return await c.post(f"/jobs/{jid}/rate")
    return await c.post("/jobs/rate-all?scope=saved")


@pytest.mark.anyio
@pytest.mark.parametrize("how", ["one", "all"])
@pytest.mark.parametrize("text", [FULL, STUB])
async def test_not_enough_info_does_not_replace_a_score_on_the_same_text(
    board, how, text
):
    c, llm, _, db, uid = board
    jid = await _one(db, uid, full_text=text)
    llm.responses = [_unsure()]
    r = await _rescore(c, jid, how)
    if how == "one":
        assert r.status_code == 502 and "old score is kept" in r.json()["detail"]
    body = (await c.get(f"/jobs/{jid}")).json()
    assert (body["score"], body["verdict"]) == (8, OLD["verdict"])
    usage = (await db.users.find_one({})).get("usage") or {}
    assert not usage.get("ratings")  # nothing was given, nothing is counted


@pytest.mark.anyio
@pytest.mark.parametrize("how", ["one", "all"])
async def test_after_new_text_not_enough_info_does_replace_the_score(
    board, fetched, how
):
    c, llm, _, db, uid = board
    jid = await _one(db, uid, full_text=STUB)
    await _refresh(c, jid, "brief")
    llm.responses = [_unsure()]
    assert (await _rescore(c, jid, how)).status_code == 200
    body = (await c.get(f"/jobs/{jid}")).json()
    assert body["score"] is None and body["verdict"].startswith(UNSURE)
