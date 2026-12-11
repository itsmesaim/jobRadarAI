"""Work rights: one saved yes/no answer, decided in code, never guessed by the model.

Reject only when the job explicitly says no sponsorship AND the user answered No.
Everything else is a note."""

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from deps import get_current_user
from routes import users as users_routes
from services import rating, work_rights as wr
from tests.test_rating import JD, USER, _job, _rating, llm  # noqa: F401  (fixture)

NO_SPONSOR = JD + " Please note we are unable to offer visa sponsorship for this role."
IRISH_JOB = {"location": "Dublin, Ireland"}


# ── the visa bug: fields must be saved and returned ──────────────────────────
@pytest.fixture
async def api(mongo_db):
    uid = ObjectId()
    await mongo_db.users.insert_one({"_id": uid, "email": "u@example.com", "name": "U"})

    async def current():
        return await mongo_db.users.find_one({"_id": uid})

    app = FastAPI()
    app.include_router(users_routes.router)
    app.dependency_overrides[get_current_user] = current
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as c:
        yield c, mongo_db, uid


@pytest.mark.anyio
async def test_visa_country_type_and_answer_are_saved_and_returned(api):
    c, db, uid = api
    body = {
        "visa_country": "Ireland",
        "visa_type": "Stamp 1G",
        "can_work_without_sponsorship": "yes",
    }
    r = await c.patch("/users/preferences", json=body)
    assert r.status_code == 200, r.text
    saved = await db.users.find_one({"_id": uid})
    assert saved["visa_country"] == "Ireland" and saved["visa_type"] == "Stamp 1G"
    assert saved["can_work_without_sponsorship"] == "yes"
    got = (await c.get("/users/preferences")).json()
    assert (
        got["visa_country"],
        got["visa_type"],
        got["can_work_without_sponsorship"],
    ) == ("Ireland", "Stamp 1G", "yes")


@pytest.mark.anyio
async def test_unknown_answer_is_stored_as_not_answered(api):
    c, db, uid = api
    await c.patch(
        "/users/preferences", json={"can_work_without_sponsorship": "maybe??"}
    )
    assert (await db.users.find_one({"_id": uid}))["can_work_without_sponsorship"] == ""


@pytest.mark.anyio
async def test_saved_visa_fields_reach_the_cv_header(api):
    from services.cv_latex_boilerplate import _work_auth_line

    c, db, uid = api
    await c.patch(
        "/users/preferences", json={"visa_country": "Ireland", "visa_type": "Stamp 1G"}
    )
    assert (
        _work_auth_line(await db.users.find_one({"_id": uid}))
        == "Eligible to work in Ireland (Stamp 1G)"
    )


# ── detecting an explicit "no sponsorship" ───────────────────────────────────
@pytest.mark.parametrize(
    "text",
    [
        "We are unable to offer visa sponsorship.",
        "No visa sponsorship available.",
        "Sponsorship is not available for this role.",
        "We cannot sponsor work permits.",
        "Candidates must already have the right to work in Ireland without sponsorship.",
        "This role does not offer sponsorship.",
        "Applicants must not require sponsorship.",
    ],
)
def test_explicit_no_sponsorship_is_detected(text):
    assert wr.says_no_sponsorship(text)


@pytest.mark.parametrize(
    "text",
    [
        "We offer visa sponsorship for the right candidate.",
        "Sponsorship available for senior hires.",
        "Join our sponsorship team and sponsor events.",
        "We sponsor a local football club.",
        "",
    ],
)
def test_ordinary_sponsor_words_are_not_a_rejection_signal(text):
    assert wr.says_no_sponsorship(text) is None


# ── rating decisions ─────────────────────────────────────────────────────────
async def _rate(llm, answer, jd=NO_SPONSOR, job_extra=None, **user_extra):  # noqa: F811
    llm.responses = [_rating(score=8)]
    job = {**_job(), "full_text": jd, **(job_extra or {})}
    user = {
        **USER,
        "can_work_without_sponsorship": answer,
        "visa_country": "Ireland",
        "visa_type": "Stamp 1G",
        **user_extra,
    }
    return await rating.rate_job_for_user(job, user)


@pytest.mark.anyio
async def test_no_answer_plus_explicit_no_sponsorship_rejects(llm):  # noqa: F811
    r = await _rate(llm, "no", job_extra=IRISH_JOB)
    assert (
        r["auto_reject"] is True
        and r["structural_mismatch"] is True
        and r["score"] <= 2
    )
    assert "sponsorship" in r["work_rights_note"].lower()


@pytest.mark.anyio
async def test_irish_stamp_1g_user_is_not_rejected_by_a_no_sponsorship_job(
    llm,
):  # noqa: F811
    r = await _rate(llm, "yes", job_extra=IRISH_JOB)
    assert (
        r["auto_reject"] is False and r["score"] == 8 and not r.get("work_rights_note")
    )


@pytest.mark.anyio
@pytest.mark.parametrize("answer", ["complicated", ""])
async def test_complicated_or_unanswered_is_a_note_not_a_rejection(llm, answer):  # noqa: F811
    r = await _rate(llm, answer, job_extra=IRISH_JOB)
    assert r["auto_reject"] is False and r["score"] == 8
    assert "sponsorship" in r["work_rights_note"].lower()


@pytest.mark.anyio
async def test_no_answer_but_job_does_not_say_no_sponsorship_is_untouched(
    llm,
):  # noqa: F811
    r = await _rate(llm, "no", jd=JD, job_extra=IRISH_JOB)
    assert (
        r["auto_reject"] is False and r["score"] == 8 and not r.get("work_rights_note")
    )


@pytest.mark.anyio
async def test_no_answer_for_ireland_does_not_reject_a_german_job(llm):  # noqa: F811
    r = await _rate(llm, "no", job_extra={"location": "Berlin, Germany"})
    assert (
        r["auto_reject"] is False
        and r["score"] == 8
        and "sponsorship" in r["work_rights_note"].lower()
    )


@pytest.mark.anyio
async def test_no_answer_without_a_country_applies_to_every_job(llm):  # noqa: F811
    r = await _rate(
        llm, "no", visa_country="", job_extra={"location": "Berlin, Germany"}
    )
    assert r["auto_reject"] is True


@pytest.mark.anyio
async def test_prompt_states_the_answer_and_forbids_guessing(llm):  # noqa: F811
    await _rate(llm, "yes", job_extra=IRISH_JOB)
    prompt = llm.prompt_text()
    assert "Can work in Ireland without sponsorship: Yes" in prompt
    assert "do not judge visa" in prompt.lower()
