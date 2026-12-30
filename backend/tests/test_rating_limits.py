"""Score limits kept in code, no AI-engineer weighting, and no
default settings told as the user's own words."""

import pytest

from services import rating
from tests.test_abuse_limits import api  # noqa: F401
from tests.test_rating import USER, _job, _rating, llm  # noqa: F401

POST = (
    "Backend Engineer in Cork. We build a booking platform for hotels and restaurants.\n"
    "You should know Python and Terraform, and be willing to learn Kafka.\n"
    "Bonus: Kubernetes, Elixir.\n"
    "You need 5+ years of backend work.\n"
    "On site four days a week with the warehouse team, some Saturdays.\n"
) * 2


async def _rate(
    llm, *, user=USER, title="Backend Engineer", text=POST, **kw
):  # noqa: F811
    llm.responses = [_rating(**{"score": 9, **kw})]
    job = {**_job(), "title": title, "full_text": text}
    return await rating.rate_job_for_user(job, user)


def gap(text, quote, kind="", tier="Essential"):
    return f"[{'Check' if kind else tier}] {text} || {quote}"


def shown(g):
    return g.split("] ", 1)[1].split(" || ")[0]


# ── One missing must-have, proven by a line of the post, caps the score at 5 ──
@pytest.mark.anyio
@pytest.mark.parametrize(
    "g",
    [
        gap("Terraform not evidenced", "You should know Python and Terraform"),
        gap("Terraform not evidenced", "you should know python, and terraform!"),
    ],
)
async def test_one_proven_must_have_gap_caps_the_score_at_5(llm, g):  # noqa: F811
    r = await _rate(llm, gaps=[g])
    assert r["score"] == 5
    assert r["gaps"] == [f"[Essential] {shown(g)}"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "g",
    [
        # the post never says it
        gap("No regulated banking background", "experience in regulated banking"),
        gap("No regulated banking background", ""),
        # a real line of the post, but about something else
        gap("No regulated banking background", "You should know Python and Terraform"),
        gap("No regulated engineering background", "Backend Engineer in Cork"),
        # the post asks for willingness, or calls it a bonus
        gap("Kafka not evidenced", "be willing to learn Kafka"),
        gap("Kafka not evidenced", "Kafka"),
        gap("Elixir not evidenced", "Elixir"),
        # where and when you work is not a missing skill
        gap("Lives in Dublin", "On site four days a week", "place_or_hours"),
        gap("On site four days a week, lives in Dublin", "On site four days a week"),
    ],
)
async def test_a_gap_that_is_no_must_have_does_not_cap(llm, g):  # noqa: F811
    r = await _rate(llm, gaps=[g])
    assert r["score"] == 9
    assert not any(x.startswith("[Essential]") for x in r["gaps"])


@pytest.mark.anyio
@pytest.mark.parametrize(
    "text,line",
    [
        # jobs 12 and 17 of the paid run: a duty, and experience that is close
        (
            "No consumer booking product; closest is restaurant ordering",
            "You will build the whole product: a booking platform for fitness coaches.",
        ),
        (
            "No AI tools deployed on customer sites; freelance delivery is adjacent",
            "Sit with customers and ship agent based tools to customer sites in the UK.",
        ),
        # a practice is shown by the work, not by its name
        ("SEO not named", "You need React, TypeScript and attention to SEO."),
        # the tool belongs to another part of the line than the one quoted
        ("Kafka not named", "You need strong Python, and willingness to learn Kafka."),
        ("Python depth is thin", "You must have strong Python."),  # the CV names it
    ],
)
async def test_a_judgement_about_experience_does_not_cap(llm, text, line):  # noqa: F811
    r = await _rate(
        llm, text=f"{line} We are a team in Cork. " * 5, gaps=[gap(text, line)]
    )
    assert r["score"] == 9


@pytest.mark.anyio
async def test_the_quote_is_not_shown_and_the_answer_stays_plain_text(
    llm,
):  # noqa: F811
    r = await _rate(llm, gaps=[gap("Terraform not shown", "know Python and Terraform")])
    assert "||" not in " ".join(r["gaps"])
    # A nested answer made DeepSeek reply with nothing in 11 of 50 calls.
    assert "$defs" not in rating.JobRating.model_json_schema()


@pytest.mark.anyio
async def test_several_wrong_essentials_still_do_not_cap(llm):  # noqa: F811
    r = await _rate(
        llm,
        gaps=[
            gap("Kafka not evidenced", "willing to learn Kafka"),
            gap("Lives in Dublin", "On site four days a week", "place_or_hours"),
        ],
    )
    assert r["score"] == 9


@pytest.mark.anyio
async def test_a_condition_is_shown_without_a_must_have_tag(llm):  # noqa: F811
    g = gap("Some Saturdays", "some Saturdays", "place_or_hours", "Preferred")
    assert (await _rate(llm, gaps=[g]))["gaps"] == ["To check: Some Saturdays"]


def test_a_quote_over_a_wrapped_line_is_found():
    post = "You should know Python\nand Terraform well today"
    assert rating._asked_in("Terraform", "should know Python and Terraform well", post)


@pytest.mark.parametrize(
    "line,quote,must",
    [
        ("Python and Terraform would be a plus.", "Python and Terraform", False),
        (
            "About three years of experience is typical.",
            "three years of experience",
            False,
        ),
        ("Terraform is a must.", "Terraform", True),
        ("Terraform is not required.", "Terraform", False),
        ("Required: Python, Terraform, AWS.", "Terraform", True),
    ],
)
def test_what_the_post_says_decides_not_the_tag(line, quote, must):
    assert bool(rating._asked_in(f"{quote} not shown", quote, line)) is must


# ── Range and structural mismatch ──
@pytest.mark.anyio
@pytest.mark.parametrize("given,stored", [(85, 10), (-3, 1), (0, 1), (7, 7)])
async def test_the_score_stays_between_1_and_10(llm, given, stored):  # noqa: F811
    assert (await _rate(llm, score=given, gaps=[]))["score"] == stored


@pytest.mark.anyio
async def test_a_structural_mismatch_is_3_or_below(llm):  # noqa: F811
    r = await _rate(llm, gaps=[], structural_mismatch=True)
    assert r["score"] == 3


# ── A job above the user's level ──
PLAIN = "We build a booking platform in Python and FastAPI for hotels. " * 6


@pytest.mark.anyio
@pytest.mark.parametrize(
    "level,title,text,score",
    [
        ("junior", "Senior Backend Engineer", PLAIN, 5),
        ("junior", "Backend Engineer", PLAIN + "5+ years of experience.", 5),
        ("junior", "Backend Engineer", PLAIN + "2 years of experience.", 9),
        ("junior", "Junior Engineer, Senior Care", PLAIN, 9),
        ("mid", "Senior Backend Engineer", PLAIN, 9),
        ("mid", "VP of Engineering", PLAIN, 5),
        ("senior", "Senior Backend Engineer", PLAIN + "8+ years of experience.", 9),
        (
            None,
            "Senior Backend Engineer",
            PLAIN,
            9,
        ),  # never said: nothing to hold them to
    ],
)
async def test_a_job_above_the_level_is_5_at_most(  # noqa: F811
    llm, level, title, text, score
):
    user = {**USER, "experience_level": level} if level else USER
    r = await _rate(llm, user=user, title=title, text=text, gaps=[])
    assert r["score"] == score
    assert ("above your level" in " ".join(r["gaps"])) == (score == 5)


# ── The prompt ──
def test_the_prompt_has_no_extra_weight_for_ai_engineers():
    p = rating.RATING_SYSTEM_PROMPT
    assert "AGENTIC" not in p.upper()
    assert "heavy positive weight" not in p.lower()
    assert "technical recruiter" not in p.lower()


def test_a_limited_skill_is_not_a_full_match():
    assert "(familiar)" in rating.RATING_SYSTEM_PROMPT


@pytest.mark.anyio
async def test_settings_the_user_never_saved_are_not_specified(llm):  # noqa: F811
    await _rate(llm, gaps=[])
    prompt = llm.prompt_text()
    assert "Stated experience level: not specified" in prompt
    assert "Acceptable work modes: not specified" in prompt


@pytest.mark.anyio
async def test_a_save_does_not_store_work_modes_nobody_picked(api):  # noqa: F811
    c, db, uid, _ = api
    assert (
        await c.patch("/users/preferences", json={"nationality": "Irish"})
    ).status_code == 200
    assert "work_mode" not in await db.users.find_one({"_id": uid})
    modes = {"remote": True, "hybrid": False, "onsite": True}
    await c.patch("/users/preferences", json={"work_mode": modes})
    await c.patch("/users/preferences", json={"nationality": "French"})
    assert (await db.users.find_one({"_id": uid}))["work_mode"] == modes
