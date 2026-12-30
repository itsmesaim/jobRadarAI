"""rate_job_for_user end to end with a fake LLM + fake embeddings (no DB, no API)."""

import pytest

from services import ai_models, rating
from services.rating import JobRating
from tests.conftest import FakeEmbeddings, FakeStructuredLLM

EMB = FakeEmbeddings()
JD = (
    "Backend Engineer. Required: Python, FastAPI, PostgreSQL. Preferred: Kubernetes. "
    "You will build REST APIs and own services end to end. " * 4
)
USER = {
    "about_me": "Five years shipping Python APIs.",
    "cv": {
        "structured": {
            "name": "Riley Tester",
            "summary": "Backend developer",
            "skills": [
                {"category": "Backend", "items": ["Python", "FastAPI", "MongoDB"]}
            ],
            "experience": [
                {"title": "Engineer", "company": "Acme", "bullets": ["Built APIs"]}
            ],
        }
    },
}


def _job():
    return {
        "_id": "64b000000000000000000001",
        "title": "Backend Engineer",
        "full_text": JD,
        "jd_chunks": [{"text": JD, "embedding": EMB.embed_query(JD)}],
    }


def _rating(**kw):
    base = dict(
        score=8,
        matched_strengths=["Python and FastAPI APIs"],
        gaps=["[Preferred] Kubernetes not evidenced"],
        verdict="Strong Python FastAPI backend fit, apply.",
        auto_reject=False,
    )
    return JobRating(**{**base, **kw})


@pytest.fixture
def llm(monkeypatch):
    fake = FakeStructuredLLM([])

    async def one(*a, **k):
        return 1.0

    async def no_emb(*a, **k):
        return None

    async def no_sleep(*a, **k):
        return None

    monkeypatch.setattr(rating, "get_rating_llm", lambda **k: fake)
    monkeypatch.setattr(rating, "get_embeddings", lambda: EMB)
    monkeypatch.setattr(
        rating, "_get_jd_embedding", no_emb
    )  # skip calibration DB lookup
    monkeypatch.setattr(rating.asyncio, "sleep", no_sleep)
    return fake


@pytest.mark.anyio
async def test_no_cv_short_circuits(llm):
    r = await rating.rate_job_for_user(_job(), {})
    assert r["score"] == 0 and "No CV" in r["verdict"]
    assert llm.calls == []


@pytest.mark.anyio
async def test_thin_jd_not_sent_to_llm(llm):
    r = await rating.rate_job_for_user({**_job(), "full_text": "Short"}, USER)
    assert r["score"] is None and r["insufficient_info"] and "too short" in r["verdict"]
    assert llm.calls == []


@pytest.mark.anyio
async def test_happy_path_prompt_and_result(llm):
    llm.responses = [_rating()]
    r = await rating.rate_job_for_user(_job(), USER)
    assert r["score"] == 8
    assert r["rated_by_model"].endswith("fake-model")
    prompt = llm.prompt_text()
    assert "<<<JOB_DESCRIPTION>>>" in prompt  # JD fenced as untrusted
    # about_me goes before the JD so the model reads it first
    assert prompt.index("Five years shipping") < prompt.index("<<<JOB_DESCRIPTION>>>")


@pytest.mark.anyio
async def test_two_essential_gaps_cap_score_at_5(llm):
    llm.responses = [
        _rating(
            score=9,
            gaps=["[Essential] Kubernetes clusters", "[Essential] Terraform modules"],
        )
    ]
    text = JD + "You need Kubernetes and Terraform as well as Kafka."
    r = await rating.rate_job_for_user({**_job(), "full_text": text}, USER)
    assert r["score"] == 5


@pytest.mark.anyio
async def test_gap_duplicating_a_strength_is_dropped(llm):
    llm.responses = [
        _rating(
            matched_strengths=["FastAPI REST services"],
            gaps=["[Essential] FastAPI REST services", "[Preferred] Kubernetes"],
        )
    ]
    r = await rating.rate_job_for_user(_job(), USER)
    assert r["gaps"] == ["[Preferred] Kubernetes"]


@pytest.mark.anyio
async def test_rate_limit_is_retried(llm):
    llm.responses = [RuntimeError("429 rate_limit, try again in 5ms"), _rating()]
    r = await rating.rate_job_for_user(_job(), USER)
    assert r["score"] == 8 and len(llm.calls) == 2


@pytest.mark.anyio
async def test_llm_never_parses_returns_failed_rating(llm):
    llm.responses = [None] * 10
    r = await rating.rate_job_for_user(_job(), USER)
    assert r["score"] == 0 and r["verdict"].startswith("Rating failed")


@pytest.mark.anyio
async def test_hard_error_returns_failed_rating(llm):
    llm.responses = [ValueError("bad key")]
    r = await rating.rate_job_for_user(_job(), USER)
    # raw provider error stays in the logs, never in the user-facing verdict
    assert r["score"] == 0 and r["verdict"] == "Rating failed. Try again later."
    assert "bad key" not in r["verdict"]


# ── small pure helpers ──────────────────────────────────────────────────────


def test_alternatives_gap_dropped_when_candidate_has_one():
    _, gaps = rating._clean_rating_lists(
        [], ["[Essential] SQL databases such as MariaDB or MongoDB"], ["MongoDB"]
    )
    assert gaps == []


def test_empty_tag_prefix_is_removed_from_gaps():
    # the model sometimes writes "[]" instead of [Essential] or [Preferred]
    _, gaps = rating._clean_rating_lists(
        [],
        [
            "[] No explicit evidence of Kubernetes",
            "[ ] Cloud cost work",
            "[Essential] Go",
        ],
        [],
    )
    assert gaps == [
        "No explicit evidence of Kubernetes",
        "Cloud cost work",
        "[Essential] Go",
    ]


def test_billable_and_skip_rules():
    assert not rating.is_billable_rating({"verdict": ""})
    assert rating.is_billable_rating({"verdict": "Strong fit"})
    uid = "u1"
    assert not rating._should_skip_rating({}, uid)
    assert rating._should_skip_rating(
        {"ratings": {uid: {"score": 7}}, "full_text": JD}, uid
    )
    assert not rating._should_skip_rating({"ratings": {uid: {"score": 0}}}, uid)


@pytest.mark.parametrize(
    "line",
    [
        "Unit testing with pytest is not evidenced, but overall engineering cadence is shown",
        "Kubernetes not evidenced",
        "No demonstrated Terraform experience",
        "Lack of evidence for GraphQL",
        "AWS usage is not shown on the CV",
    ],
)
def test_a_not_evidenced_line_never_stays_under_strengths(line):
    strengths, gaps = rating._clean_rating_lists(
        ["FastAPI REST services", line], [], ["Python"], set()
    )
    assert strengths == ["FastAPI REST services"]
    assert any(line in g for g in gaps)


def test_moved_line_is_tagged_and_not_duplicated():
    strengths, gaps = rating._clean_rating_lists(
        ["Must-have Git is not evidenced"],
        ["[Preferred] Must-have Git is not evidenced"],
        [],
        set(),
    )
    assert strengths == [] and len(gaps) == 1
    s2, g2 = rating._clean_rating_lists(
        ["Must-have pytest not evidenced"], [], [], set()
    )
    assert g2[0].startswith("[Essential]")
    s3, g3 = rating._clean_rating_lists(["Nice AWS not evidenced"], [], [], set())
    assert g3[0].startswith("[Preferred]")


@pytest.mark.parametrize(
    "line",
    [
        "Strong evidence of FastAPI in production",
        "Shown a 40% latency cut",
        "Experience with Docker",
    ],
)
def test_real_strengths_are_left_alone(line):
    strengths, gaps = rating._clean_rating_lists([line], [], [], set())
    assert strengths == [line] and gaps == []
