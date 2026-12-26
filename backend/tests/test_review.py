"""Review screen data: every changed or generated sentence beside its source."""

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi import HTTPException

import services.apply_pack as ap
from routes import jobs as jobs_routes
from services import claim_check as cc
from services import review

CASE = json.loads((Path(__file__).parent / "fixtures" / "alex_sample.json").read_text())
CV, JOB = CASE["cv"], CASE["job"]
USER = {"cv": {"structured": CV}, "about_me": CASE["about_me"]}
E1 = CV["experience"][0]["bullets"]
CHANGED = "Set up automated testing and CI with pytest for five repositories"
SUMMARY = "Backend engineer who builds APIs."
OPEN = "I build FastAPI services."
CLOSE = "I would like to talk."
SOURCES = {
    cc._norm(CHANGED): ["E1.4"],
    cc._norm(SUMMARY): ["S"],
    cc._norm(OPEN): ["E1.1"],
    cc._norm(CLOSE): ["A"],
}


def _content():
    return ap.ApplyPackContent(
        ats_alignment_pct=0,
        ats_keywords_matched=[],
        ats_keywords_missing=[],
        tailored_summary=SUMMARY,
        tailored_experience=[
            ap.TailoredRole(
                company="Northwind Labs",
                bullets=[
                    ap.TailoredBullet(text=t, has_real_metric=False)
                    for t in (E1[0], CHANGED)
                ],
            )
        ],
        cover_letter=ap.CoverLetterParts(
            strongest_match=OPEN, concrete_example="", gaps_named=[], close=CLOSE
        ),
        selected_projects=[
            ap.SelectedProject(name="Ledger", bullets=["Built the API and web client"])
        ],
    )


def _built():
    return review.build(_content(), user=USER, job=JOB, sources=SOURCES)


def _by_text(data, text):
    return next(i for i in data["items"] if i["text"] == text)


def test_lists_summary_letter_and_changed_bullets_with_sources_only():
    items = _built()["items"]
    assert [i["text"] for i in items] == [SUMMARY, OPEN, CLOSE, CHANGED]
    assert all(i["state"] == "pending" and i["sources"] for i in items)
    assert items[3]["sources"] == [{"from": "cv", "text": E1[3]}]
    assert items[2]["sources"][0]["from"] == "about"


def test_edit_remove_and_accept_change_the_content():
    data = _built()
    review.act(
        data, _by_text(data, CHANGED)["id"], "edit", "Added pytest to 5 repositories"
    )
    review.act(data, _by_text(data, CLOSE)["id"], "remove")
    review.act(data, _by_text(data, OPEN)["id"], "accept")
    content = ap.ApplyPackContent(**review.apply(data))
    bullets = content.tailored_experience[0].bullets
    assert [b.text for b in bullets] == [E1[0], "Added pytest to 5 repositories"]
    assert bullets[1].has_real_metric  # the user's words are printed as typed
    assert (content.cover_letter.close, content.cover_letter.strongest_match) == (
        "",
        OPEN,
    )
    assert [i["state"] for i in data["items"]] == [
        "pending",
        "accepted",
        "removed",
        "edited",
    ]


def test_a_removed_item_can_be_brought_back():
    data = _built()
    item = _by_text(data, CLOSE)["id"]
    review.act(data, item, "remove")
    review.act(data, item, "accept")
    assert review.apply(data)["cover_letter"]["close"] == CLOSE


def test_the_last_line_of_a_job_cannot_be_removed():
    content = _content()
    content.tailored_experience[0].bullets = content.tailored_experience[0].bullets[1:]
    data = review.build(content, user=USER, job=JOB, sources=SOURCES)
    with pytest.raises(ValueError):
        review.act(data, _by_text(data, CHANGED)["id"], "remove")
    assert _by_text(data, CHANGED)["state"] == "pending"


def test_rebuilding_only_the_cv_keeps_the_reviewed_letter():
    old = _built()
    review.act(old, _by_text(old, OPEN)["id"], "edit", "My own opening.")
    fresh = _built()
    merged = review.carry("cv", old, fresh)
    assert _by_text(merged, "My own opening.")["state"] == "edited"
    assert review.apply(merged)["cover_letter"]["strongest_match"] == "My own opening."
    assert _by_text(merged, SUMMARY)["state"] == "pending"


async def _seed(db, owner="u1"):
    stamp = datetime(2026, 12, 1, tzinfo=timezone.utc)
    content, data = _content(), _built()
    job = await db.jobs.insert_one(
        {
            "crawled_by": owner,
            "title": JOB["title"],
            "company": JOB["company"],
            "ratings": {"u1": {"rated_at": stamp, "score": 70}},
            "apply_pack_cache": {
                "u1": {
                    "content": content.model_dump(),
                    "review": data,
                    "pack": "old",
                    "rated_at": stamp,
                }
            },
        }
    )
    return str(job.inserted_id), {**USER, "_id": "u1", "name": "Alex"}


@pytest.mark.anyio
async def test_route_saves_an_edit_and_the_pdf_content_follows(mongo_db):
    job_id, user = await _seed(mongo_db)
    before = await jobs_routes.get_pack_review(job_id, user=user)
    assert before["pending"] == 4 and before["has_opening"]
    item = _by_text(before, OPEN)["id"]
    after = await jobs_routes.update_pack_review(
        job_id,
        item,
        jobs_routes.ReviewAction(action="edit", text="My own opening."),
        user=user,
    )
    assert after["pending"] == 3
    _, parsed = await jobs_routes._get_cached_apply_pack_content(job_id, user)
    assert parsed.cover_letter.strongest_match == "My own opening."


@pytest.mark.anyio
async def test_route_accept_all(mongo_db):
    job_id, user = await _seed(mongo_db)
    out = await jobs_routes.update_pack_review(
        job_id, "all", jobs_routes.ReviewAction(action="accept"), user=user
    )
    assert out["pending"] == 0


@pytest.mark.anyio
async def test_route_rejects_unknown_item_and_other_users_job(mongo_db):
    job_id, user = await _seed(mongo_db)
    for item, who in (("nope", user), ("all", {**user, "_id": "u2"})):
        with pytest.raises(HTTPException) as err:
            await jobs_routes.update_pack_review(
                job_id, item, jobs_routes.ReviewAction(action="accept"), user=who
            )
        assert err.value.status_code == 404


def _sources_of(line, ids):
    content = _content()
    content.cover_letter = ap.CoverLetterParts(
        strongest_match=line, concrete_example="", gaps_named=[], close=""
    )
    data = review.build(content, user=USER, job=JOB, sources={cc._norm(line): ids})
    return [s["text"] for s in _by_text(data, line)["sources"]]


def test_shows_the_two_closest_cv_lines_and_no_title_lines():
    line = "I moved batch jobs to async workers and owned MongoDB schema design."
    ids = ["E1.1", "E1.2", "E1.3", "E1.4", "E1"]
    assert sorted(_sources_of(line, ids)) == sorted([E1[1], E1[2]])


def test_posting_title_company_and_city_are_hidden_beside_a_better_source():
    facts = cc.fact_sheet(USER, JOB)
    heads = [
        k
        for k, v in facts.items()
        if v in (JOB["title"], JOB["company"], JOB["location"])
    ]
    assert len(heads) == 3
    assert _sources_of(
        "I want to talk about AI features at Acme Cloud.", [*heads, "A"]
    ) == [facts["A"]]


def test_a_title_line_is_shown_when_it_is_the_only_source():
    facts = cc.fact_sheet(USER, JOB)
    assert _sources_of("I am a software engineer at Northwind Labs.", ["E1"]) == [
        facts["E1"]
    ]
    heads = [
        k
        for k, v in facts.items()
        if v in (JOB["title"], JOB["company"], JOB["location"])
    ]
    assert (
        len(_sources_of("I would like the Backend Engineer role at Acme Cloud.", heads))
        == 2
    )


@pytest.mark.anyio
async def test_the_review_is_shown_once_per_pack_and_the_choice_is_kept_on_the_server(
    mongo_db,
):
    job_id, user = await _seed(mongo_db)
    assert (await jobs_routes.get_pack_review(job_id, user=user))["seen"] is False
    assert await jobs_routes.mark_pack_review_seen(job_id, user=user) == {"seen": True}
    # a later request (a reload, another tab) still sees it, even with lines pending
    again = await jobs_routes.get_pack_review(job_id, user=user)
    assert again["seen"] is True and again["pending"] == 4
    # editing a line afterwards does not bring the screen back
    item = _by_text(again, OPEN)["id"]
    after = await jobs_routes.update_pack_review(
        job_id, item, jobs_routes.ReviewAction(action="accept"), user=user
    )
    assert after["seen"] is True


@pytest.mark.anyio
async def test_a_rebuilt_pack_asks_again():
    old = _built()
    old["seen"] = True
    assert review.summary(old)["seen"] is True
    for fresh in (_built(), review.carry("cv", old, _built())):
        assert review.summary(fresh)["seen"] is False


@pytest.mark.anyio
async def test_marking_seen_needs_your_own_pack(mongo_db):
    job_id, user = await _seed(mongo_db)
    with pytest.raises(HTTPException) as err:
        await jobs_routes.mark_pack_review_seen(job_id, user={**user, "_id": "u2"})
    assert err.value.status_code == 404
