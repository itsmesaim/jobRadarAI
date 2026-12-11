"""Job list order: sort=score puts the best match first and unscored jobs last."""

from datetime import datetime, timedelta, timezone

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from deps import get_current_user
from routes import jobs as jobs_routes


@pytest.fixture
async def client(mongo_db):
    user = {"_id": ObjectId(), "email": "l@example.com", "name": "L"}
    await mongo_db.users.insert_one(user)
    uid = str(user["_id"])
    now = datetime.now(timezone.utc)
    docs = []
    for i, (title, score) in enumerate(
        [("Newest", 5), ("Middle", 9), ("Old", None), ("Older", 7)]
    ):
        doc = {
            "crawled_by": uid,
            "title": title,
            "company": f"Co{i}",
            "url": f"https://example.com/{i}",
            "full_text": "x" * 300,
            "crawled_at": now - timedelta(days=i),
            "posted_at": now - timedelta(days=i),
        }
        if score is not None:
            doc["ratings"] = {uid: {"score": score, "verdict": "v"}}
        docs.append(doc)
    await mongo_db.jobs.insert_many(docs)

    async def current_user():
        return await mongo_db.users.find_one({"_id": user["_id"]})

    app = FastAPI()
    app.include_router(jobs_routes.router)
    app.dependency_overrides[get_current_user] = current_user
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        yield c


async def _titles(c, **params):
    r = await c.get("/jobs", params=params)
    assert r.status_code == 200, r.text
    return [j["title"] for j in r.json()["jobs"]]


@pytest.mark.anyio
async def test_default_is_newest_first(client):
    assert await _titles(client) == ["Newest", "Middle", "Old", "Older"]


@pytest.mark.anyio
async def test_score_sort_best_first_unscored_last(client):
    assert await _titles(client, sort="score") == ["Middle", "Older", "Newest", "Old"]


@pytest.mark.anyio
async def test_bad_sort_rejected(client):
    assert (await client.get("/jobs", params={"sort": "random"})).status_code == 422
