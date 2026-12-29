"""P6: missing must-haves limit the score also when the model gives them no tag."""

# ruff: noqa: F811  (imported fixtures)

import pytest
from bson import ObjectId

from services import rating
from tests.test_rescore_keeps_scores import board  # noqa: F401
from services.rating import JobRating

JD = (
    "We are a small team building a trading system. You need Rust, Kafka and gRPC, and you "
    "will own services from design to release. Kubernetes would be a bonus. "
) * 3


async def _score_the_user_sees(board, gaps):
    c, llm, _, db, _ = board
    llm.responses = [
        JobRating(
            score=9,
            matched_strengths=["Python APIs"],
            gaps=gaps,
            verdict="Good fit for the trading system team.",
            auto_reject=False,
        )
    ]
    job = await db.jobs.find_one({})
    await db.jobs.update_one({"_id": ObjectId(job["_id"])}, {"$set": {"full_text": JD}})
    assert (await c.post(f"/jobs/{job['_id']}/rate")).status_code == 200
    return (await c.get(f"/jobs/{job['_id']}")).json()["score"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "gaps",
    [
        ["Rust not evidenced", "Kafka not evidenced", "gRPC not evidenced"],
        ["[essential] Rust not evidenced", "**[Essential]** Kafka not evidenced"],
        ["Must have: Rust", "[Essential] Kafka not evidenced"],
    ],
)
async def test_missing_must_haves_limit_the_score_without_a_clean_tag(board, gaps):
    assert await _score_the_user_sees(board, gaps) == 6


@pytest.mark.anyio
@pytest.mark.parametrize(
    "gaps",
    [
        ["[Preferred] Kubernetes not evidenced", "[preferred] gRPC not evidenced"],
        ["Rust not evidenced"],  # one missing must-have never limited the score
    ],
)
async def test_nice_to_haves_and_a_single_gap_leave_the_score(board, gaps):
    assert await _score_the_user_sees(board, gaps) == 9


def test_the_prompt_says_what_to_do_without_headings():
    assert "no heading" in rating.RATING_SYSTEM_PROMPT.lower()
