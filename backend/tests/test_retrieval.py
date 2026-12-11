"""RAG retrieval: JD chunk selection + similar-rated-jobs calibration lookup.

Fake embeddings only; similar-jobs tests use the throwaway local Mongo db.
"""

import pytest
from bson import ObjectId

from services import rating
from tests.conftest import FakeEmbeddings

EMB = FakeEmbeddings()

PY = "Required: Python and FastAPI experience building REST APIs with PostgreSQL."
FORK = "Forklift license and warehouse shift availability are mandatory for this site."
BENEFITS = "Benefits include gym membership, pension plan and free lunch on fridays."


def _job_with_chunks(texts: list[str]) -> dict:
    return {
        "_id": str(ObjectId()),
        "full_text": "\n\n".join(texts),
        "jd_chunks": [{"text": t, "embedding": EMB.embed_query(t)} for t in texts],
    }


@pytest.fixture(autouse=True)
def fake_emb(monkeypatch):
    monkeypatch.setattr(rating, "get_embeddings", lambda: EMB)


@pytest.mark.anyio
async def test_most_relevant_chunk_kept_in_original_order():
    job = _job_with_chunks([BENEFITS, FORK, PY])
    ctx = await rating._retrieve_relevant_jd_context(
        job, "python fastapi postgresql", k=2, char_budget=10_000
    )
    assert PY in ctx
    # kept chunks are re-sorted back into document order
    kept = [t for t in (BENEFITS, FORK, PY) if t in ctx]
    assert kept == sorted(kept, key=job["full_text"].index)


@pytest.mark.anyio
async def test_budget_stops_adding_chunks():
    job = _job_with_chunks([BENEFITS, FORK, PY])
    ctx = await rating._retrieve_relevant_jd_context(
        job, "python fastapi", k=3, char_budget=10
    )
    assert ctx == PY  # first (most relevant) chunk always kept, then budget is spent


@pytest.mark.anyio
async def test_short_jd_falls_back_to_head_text():
    job = {"_id": str(ObjectId()), "full_text": "Tiny JD"}
    assert await rating._retrieve_relevant_jd_context(job, "python") == "Tiny JD"


@pytest.mark.anyio
async def test_embedding_outage_falls_back_to_truncation(monkeypatch):
    class Down(FakeEmbeddings):
        async def aembed_query(self, text):
            raise RuntimeError("provider down")

    monkeypatch.setattr(rating, "get_embeddings", lambda: Down())
    job = _job_with_chunks([PY, FORK])
    ctx = await rating._retrieve_relevant_jd_context(job, "python", char_budget=20)
    assert ctx == job["full_text"][:20]


@pytest.mark.anyio
async def test_jd_that_fits_budget_is_sent_whole():
    texts = [f"Section {i}: " + ("detail " * 100) for i in range(10)]  # ~7000 chars
    job = _job_with_chunks(texts)
    ctx = await rating._retrieve_relevant_jd_context(job, "python", char_budget=12_000)
    assert all(t in ctx for t in texts)


@pytest.mark.anyio
async def test_jd_that_fits_skips_embeddings(monkeypatch):
    calls = []

    def counting_embeddings():
        calls.append(1)
        return EMB

    monkeypatch.setattr(rating, "get_embeddings", counting_embeddings)
    texts = ["x" * 1990, "y" * 2000]  # 3992 chars joined: fits a 4000 budget
    job = _job_with_chunks(texts)
    assert (
        await rating._retrieve_relevant_jd_context(job, "q", char_budget=4000)
        == job["full_text"]
    )
    assert calls == []  # a JD that fits needs no embedding call


@pytest.mark.anyio
async def test_long_jd_fills_budget_with_default_k():
    texts = [f"Section {i}: " + ("detail " * 100) for i in range(30)]  # ~21000 chars
    ctx = await rating._retrieve_relevant_jd_context(
        _job_with_chunks(texts), "python", char_budget=12_000
    )
    # k defaults to all chunks; the budget loop keeps adding by relevance until
    # 12000 chars are used (old fixed k=6 stopped at ~4300 chars here)
    kept = [t for t in texts if t in ctx]
    assert 12_000 <= sum(map(len, kept)) <= 12_000 + rating.JD_CHUNK_SIZE


# ── calibration: user's own similar past ratings ────────────────────────────


@pytest.mark.anyio
async def test_similar_rated_jobs_scoped_to_user(mongo_db):
    me, other = str(ObjectId()), str(ObjectId())

    def rated(owner, title, text, score=7, mismatch=False):
        return {
            "_id": ObjectId(),
            "crawled_by": owner,
            "title": title,
            "jd_embedding": EMB.embed_query(text),
            "ratings": {
                owner: {
                    "score": score,
                    "verdict": "ok",
                    "structural_mismatch": mismatch,
                }
            },
        }

    docs = [
        rated(me, "Python Backend Dev", PY),
        rated(me, "Warehouse Operative", FORK),
        rated(me, "Python Lead (mismatch)", PY, mismatch=True),
        rated(me, "Failed rating", PY, score=0),
        rated(other, "Other user's Python job", PY),
    ]
    await mongo_db.jobs.insert_many(docs)
    current = {"_id": str(ObjectId()), "title": "New Python role"}

    out = await rating._retrieve_similar_rated_jobs(
        {"_id": me}, current, EMB.embed_query(PY), k=3
    )
    titles = [o["title"] for o in out]
    assert titles[0] == "Python Backend Dev"
    assert "Other user's Python job" not in titles  # never leak across accounts
    assert "Python Lead (mismatch)" not in titles
    assert "Failed rating" not in titles


@pytest.mark.anyio
async def test_similar_rated_jobs_empty_without_embedding(mongo_db):
    assert (
        await rating._retrieve_similar_rated_jobs({"_id": "x"}, {"_id": "y"}, []) == []
    )


# ── Phase 4: prefilter sees confirmed facts ─────────────────────────────────

_PROFILE = {"cv": {"structured": {"summary": "Backend engineer", "skills": ["Python"]}}}


def test_cv_embedding_text_includes_about_me_and_overrides():
    user = {
        **_PROFILE,
        "about_me": "Moving into data platform work",
        "skill_overrides": {"kafka": "I used Kafka at Acme for 2 years"},
    }
    text = rating._cv_embedding_text(user)
    assert "Moving into data platform work" in text
    assert "kafka: I used Kafka at Acme for 2 years" in text
    assert "Backend engineer" in text


def test_cv_embedding_text_and_hash_change_when_fact_added():
    before = {**_PROFILE}
    after = {**_PROFILE, "skill_overrides": {"kafka": "used daily"}}
    assert rating._cv_embedding_text(before) != rating._cv_embedding_text(after)
    assert rating._cv_embedding_content_hash(
        before
    ) != rating._cv_embedding_content_hash(after)


def test_long_cv_cannot_crowd_out_confirmed_facts():
    long_cv = {"cv": {"structured": {"summary": "x " * 6000, "skills": []}}}
    user = {
        **long_cv,
        "about_me": "ABOUT_MARK",
        "skill_overrides": {"go": "OVERRIDE_MARK"},
    }
    text = rating._cv_embedding_text(user)
    assert "ABOUT_MARK" in text and "OVERRIDE_MARK" in text and len(text) <= 8000


def test_cv_embedding_text_without_profile_extras_unchanged():
    assert rating._cv_embedding_text(_PROFILE) == "Backend engineer Python"
