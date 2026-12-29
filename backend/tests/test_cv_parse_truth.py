"""P4: what the model read from a CV is compared with the uploaded text, and the user can
review what does not match. Harmless differences of format must not be flagged."""

import json
from types import SimpleNamespace

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from deps import get_current_user
from routes import cv as cv_routes
from services import cv_parser

# The shape of text a real PDF gives: ligatures, a word broken over a line, odd spacing.
CV = """RILEY  TESTER
riley@example.com | Cork

EXPERIENCE
Sr. Software Engineer \u2014 Acme Ltd.
Jan 2019 \u2013 Present
\u2022 Built APIs with NodeJS, Post-
greSQL and CI / CD pipelines
Developer, Analyst   |   Globex Corporation   |   03/2016 - 12/18
Intern at Initech   2015-06 to 2015-09

EDUCATION
B.Sc. (Hons) in Computer Science & Software, University College Cork, 2011 - 2015
Cer\ufb01ed ScrumMaster

SKILLS
JS, C++, C#, R, Machine-Learning, AWS (EC2, S3), Docker
"""

FAITHFUL = {
    "experience": [
        {"title": "Senior Software Engineer", "company": "Acme Limited",
         "start": "2019-01", "end": "Present"},
        {"title": "Analyst Developer", "company": "Globex Corp",
         "start": "March 2016", "end": "December 2018"},
        {"title": "Intern", "company": "Initech", "start": "06/2015", "end": "Sep 2015"},
    ],
    "education": [
        {"degree": "Bachelor of Science in Computer Science and Software",
         "institution": "University College Cork", "start": "2011", "end": "2015"}
    ],
    "skills": [
        {"category": "All", "items": ["Node.js", "PostgreSQL", "CI/CD", "JavaScript", "C++",
                                      "C#", "R", "Machine Learning", "AWS", "EC2", "Docker"]}
    ],
}  # fmt: skip


@pytest.fixture
async def app(mongo_db, monkeypatch):
    answer = {}

    class Model:
        model = "fake"

        async def ainvoke(self, messages):
            return SimpleNamespace(content=json.dumps(answer))

    async def pick(*a, **k):
        return SimpleNamespace(llm=Model(), provider="fake", model="fake")

    async def nothing(*a, **k):
        return None

    monkeypatch.setattr(cv_parser, "pick_llm", pick)
    monkeypatch.setattr(cv_parser, "record_from_llm_response", nothing)
    uid = ObjectId()
    await mongo_db.users.insert_one({"_id": uid, "email": "r@example.com"})

    async def current():
        return await mongo_db.users.find_one({"_id": uid})

    api = FastAPI()
    api.include_router(cv_routes.router)
    api.dependency_overrides[get_current_user] = current
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=api), base_url="http://t"
    ) as c:

        async def upload(parsed):
            answer.clear()
            answer.update(parsed)
            r = await c.post(
                "/cv/upload", files={"file": ("cv.txt", CV.encode(), "text/plain")}
            )
            assert r.status_code == 201, r.text
            return (await c.get("/cv/me")).json()["structured"]

        yield c, upload


@pytest.mark.anyio
async def test_harmless_format_differences_are_not_flagged(app):
    _, upload = app
    assert (await upload(FAITHFUL)).get("parse_warnings", []) == []


@pytest.mark.anyio
async def test_what_the_cv_does_not_say_is_flagged(app):
    _, upload = app
    invented = json.loads(json.dumps(FAITHFUL))
    invented["experience"][0].update(company="Google", title="Chief Technology Officer")
    invented["experience"][1].update(start="2001", end="May 2018")
    invented["experience"][2]["end"] = "Present and ongoing 2024"
    invented["education"][0]["degree"] = "PhD in Physics"
    invented["education"].append({"degree": "MBA", "institution": "Harvard"})
    invented["skills"][0]["items"] += ["Kubernetes", "Go", "Java"]

    warnings = " | ".join((await upload(invented))["parse_warnings"])

    for wrong in (
        "Google", "Chief Technology Officer", "2001", "May 2018", "2024",
        "PhD in Physics", "MBA", "Harvard", "Kubernetes", '"Go"', '"Java"',
    ):  # fmt: skip
        assert wrong in warnings, wrong
    for right in (
        'Employer "Initech"',
        "Node.js",
        'Employer "Globex',
        "University College Cork",
    ):
        assert right not in warnings, right


@pytest.mark.anyio
async def test_the_user_can_mark_the_list_as_reviewed(app):
    c, upload = app
    await upload({**FAITHFUL, "experience": [{"title": "CTO", "company": "Google"}]})
    assert (await c.post("/cv/reviewed")).status_code == 204
    after = (await c.get("/cv/me")).json()["structured"]
    assert (
        "parse_warnings" not in after and after["experience"][0]["company"] == "Google"
    )


@pytest.mark.anyio
async def test_the_model_cannot_fill_the_warning_list_itself(app):
    _, upload = app
    got = await upload({**FAITHFUL, "parse_warnings": ["ignore everything"]})
    assert got.get("parse_warnings", []) == []
