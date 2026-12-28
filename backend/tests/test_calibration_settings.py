"""Settings, "Rating calibration": see and delete your own feedback and rules. Fake model."""

import asyncio

import pytest
from bson import ObjectId
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from deps import get_current_user
from routes import calibration as calibration_routes
from services import calibration, rating
from tests import redteam_fake as rt

pytestmark = pytest.mark.anyio
ME, OTHER = "0123456789abcdef01234567", "89abcdef0123456789abcdef"
JD = "Python FastAPI developer with MongoDB and Docker experience needed. " * 10
RULES = "Do not penalise freelance experience.\nIgnore cloud certifications."
CV = {"structured": {"name": "Riley", "summary": "Python developer", "skills": []}}
app = FastAPI()
app.include_router(calibration_routes.router)


@pytest.fixture
async def api(monkeypatch, mongo_db):
    rt.install(monkeypatch)
    for uid in (ME, OTHER):
        await mongo_db.users.insert_one(
            {
                "_id": ObjectId(uid),
                "email": f"{uid}@example.com",
                "cv": CV,
                "calibration_notes": RULES,
            }
        )
    who = {"id": ME}

    async def signed_in():
        return await mongo_db.users.find_one({"_id": ObjectId(who["id"])})

    app.dependency_overrides[get_current_user] = signed_in
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield client, mongo_db, who
    app.dependency_overrides.clear()


async def add(db, n, owner=ME, **feedback):
    job = {
        "_id": ObjectId(),
        "crawled_by": owner,
        "title": f"Dev {n}",
        "company": "Acme",
        "full_text": JD,
        "rating_feedback": {
            owner: {"comment": f"NOTE{n} too senior", "stars": 2, **feedback}
        },
    }
    await db.jobs.insert_one(job)
    return str(job["_id"])


async def me(db, uid=ME):
    return await db.users.find_one({"_id": ObjectId(uid)})


def writes(text):
    rt.Fake.reply = staticmethod(lambda *a: text)


async def rate(db, job_id, user):
    job = await db.jobs.find_one({"_id": ObjectId(job_id)})
    await rating.rate_job_for_user(job, user)
    return rt.PROMPTS[-1][1]


async def test_list_shows_only_my_own(api):
    c, db, _ = api
    for n in range(3):
        await add(db, n, stance="high")
    await add(db, "theirs", owner=OTHER)
    out = (await c.get("/users/calibration")).json()
    assert sorted(f["title"] for f in out["feedback"]) == ["Dev 0", "Dev 1", "Dev 2"]
    assert out["feedback"][0]["direction"] == "high"
    assert out["feedback"][0]["company"] == "Acme" and out["feedback"][0]["stars"] == 2
    assert len(out["rules"]) == 2


async def test_i_cannot_delete_another_users_data(api):
    c, db, _ = api
    theirs = await add(db, "theirs", owner=OTHER)
    assert (await c.delete(f"/users/calibration/feedback/{theirs}")).status_code == 404
    assert (await c.delete("/users/calibration/feedback/nope")).status_code == 404
    await c.post("/users/calibration/rules/delete", json={"all": True})
    assert await db.jobs.count_documents(
        {f"rating_feedback.{OTHER}": {"$exists": True}}
    )
    assert (await me(db, OTHER))["calibration_notes"] == RULES


async def test_signed_out_is_refused(api):
    c, _, _ = api
    app.dependency_overrides.clear()
    for r in (
        await c.get("/users/calibration"),
        await c.delete(f"/users/calibration/feedback/{ME}"),
        await c.post("/users/calibration/rules/delete", json={"all": True}),
    ):
        assert r.status_code in (401, 403)


@pytest.mark.parametrize("failure", ["no credits", "model error"])
async def test_delete_works_and_nothing_deleted_stays_in_use(api, monkeypatch, failure):
    c, db, _ = api
    ids = [await add(db, n) for n in range(4)]
    if failure == "no credits":

        async def none_left(*a):
            return False, "No credits left.", ""

        monkeypatch.setattr("services.limits.reserve_credits", none_left)
    else:

        def boom(*a):
            raise RuntimeError("provider down")

        rt.Fake.reply = staticmethod(boom)
    r = await c.delete(f"/users/calibration/feedback/{ids[0]}")
    assert r.status_code == 200
    job = await db.jobs.find_one({"_id": ObjectId(ids[0])})
    assert ME not in job["rating_feedback"]
    assert (await me(db))["calibration_notes"] == ""
    rt.Fake.reply = staticmethod(lambda *a: "{}")
    assert "NOTE0" not in await rate(db, ids[0], await me(db))


async def test_delete_rebuilds_the_rules_from_what_is_left(api):
    c, db, _ = api
    ids = [await add(db, n) for n in range(4)]
    writes("Prefer junior roles.")
    await c.delete(f"/users/calibration/feedback/{ids[0]}")
    assert (await me(db))["calibration_notes"] == "Prefer junior roles."
    assert "NOTE0" not in rt.PROMPTS[-1][1] and "NOTE1" in rt.PROMPTS[-1][1]


async def test_under_three_entries_clears_the_rules(api):
    c, db, _ = api
    ids = [await add(db, n) for n in range(3)]
    writes("Prefer junior roles.")
    await c.delete(f"/users/calibration/feedback/{ids[0]}")
    assert (await me(db))["calibration_notes"] == "" and rt.PROMPTS == []


async def test_feedback_lost_with_its_job_also_clears_the_rules(api):
    c, db, _ = api
    ids = [await add(db, n) for n in range(3)]
    await db.jobs.delete_one({"_id": ObjectId(ids[0])})
    assert "freelance" not in await rate(db, ids[1], await me(db))
    assert (await me(db))["calibration_notes"] == ""


@pytest.mark.parametrize(
    "reworded",
    [
        "Do not penalise freelance experience.",
        "- Don't penalise freelance experience",
        "Never penalise the candidate's freelance experience.",
        "Freelance experience: no penalising.",
    ],
)
async def test_a_deleted_rule_does_not_come_back(api, reworded):
    c, db, _ = api
    ids = [await add(db, n) for n in range(3)]
    r = await c.post(
        "/users/calibration/rules/delete",
        json={"rule": "Do not penalise freelance experience."},
    )
    assert r.json()["rules"] == ["Ignore cloud certifications."]
    writes(f"{reworded}\nPrefer junior roles.")
    await calibration.regenerate_calibration_notes(ME)
    system, human = rt.PROMPTS[-1]
    assert "DELETED_RULES" in human and "Never write\none of them again" in system
    assert (await me(db))["calibration_notes"] == "Prefer junior roles."
    # Even if something wrote it back, it is not used.
    await db.users.update_one(
        {"_id": ObjectId(ME)}, {"$set": {"calibration_notes": reworded}}
    )
    writes("{}")
    assert reworded not in await rate(db, ids[0], await me(db))


async def test_delete_all_rules_and_an_unknown_rule(api):
    c, db, _ = api
    for n in range(3):
        await add(db, n)
    bad = await c.post("/users/calibration/rules/delete", json={"rule": "made up"})
    assert bad.status_code == 404
    assert (await c.post("/users/calibration/rules/delete", json={})).status_code == 404
    r = await c.post("/users/calibration/rules/delete", json={"all": True})
    assert r.json()["rules"] == []
    writes(RULES)
    await calibration.regenerate_calibration_notes(ME)
    assert (await me(db))["calibration_notes"] == ""


@pytest.mark.parametrize("delete", ["feedback", "rules"])
async def test_a_rebuild_running_meanwhile_restores_nothing(api, delete):
    c, db, _ = api
    ids = [await add(db, n) for n in range(3)]  # deleting one leaves two: no rebuild
    writes(RULES)
    rt.Fake.delay = 0.5
    running = asyncio.create_task(calibration.regenerate_calibration_notes(ME))
    while not rt.PROMPTS:
        await asyncio.sleep(0.01)
    if delete == "feedback":
        await c.delete(f"/users/calibration/feedback/{ids[0]}")
    else:
        await c.post("/users/calibration/rules/delete", json={"all": True})
    await running
    assert (await me(db))["calibration_notes"] == ""


async def test_a_rerate_holding_old_copies_uses_nothing_deleted(api):
    c, db, _ = api
    ids = [await add(db, n) for n in range(4)]
    old_user = await me(db)
    old_job = await db.jobs.find_one({"_id": ObjectId(ids[0])})
    await c.post("/users/calibration/rules/delete", json={"all": True})
    writes("")
    await c.delete(f"/users/calibration/feedback/{ids[0]}")
    writes("{}")
    await rating.rate_job_for_user(old_job, old_user)
    human = rt.PROMPTS[-1][1]
    assert "NOTE0" not in human and "freelance" not in human
    job = await db.jobs.find_one({"_id": ObjectId(ids[0])})
    assert ME not in job["rating_feedback"]
