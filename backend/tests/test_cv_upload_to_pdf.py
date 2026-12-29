"""AUDIT T6: one realistic CV from the upload route to the text of the PDF. The model is
a fake that answers with exactly what the CV says."""

import json
from types import SimpleNamespace

import fitz
import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from deps import get_current_user
from routes import cv as cv_routes
from services import cv_latex_boilerplate as bp
from services import cv_parser, pdf_compile
from tests.conftest import needs_tectonic

pytestmark = [pytest.mark.anyio, needs_tectonic]

LINK = "https://riley.dev/#/weatherly"
CV_TEXT = f"""Zoë Ó Briain
Cork, Ireland | +353 87 123 4567 | zoe@example.com

Data Engineer, Acme 2018 - 2022
Built the billing pipeline in Python.

Senior Data Engineer, Acme 2022 - Present
Led the move to Kafka.

Freelance Developer 2017 - 2018
Built websites for local shops.

Projects
Weatherly {LINK}
A weather app.

Certifications
AWS Solutions Architect

Languages
English, Gaeilge
"""
JOBS = [
    ("Data Engineer", "Acme", "2018", "2022", "Built the billing pipeline in Python."),
    ("Senior Data Engineer", "Acme", "2022", "Present", "Led the move to Kafka."),
    ("Freelance Developer", None, "2017", "2018", "Built websites for local shops."),
]
PARSED = {
    "name": "Zoë Ó Briain",
    "location": "Cork, Ireland",
    "summary": "",
    "skills": [{"category": "Backend", "items": ["Python", "Kafka"]}],
    "experience": [
        {"title": t, "company": c, "start": s, "end": e, "bullets": [b]}
        for t, c, s, e, b in JOBS
    ],
    "projects": [
        {"name": "Weatherly", "bullets": ["A weather app."], "live_url": LINK}
    ],
    "education": [],
    "certifications": ["AWS Solutions Architect"],
    "languages": ["English", "Gaeilge"],
}


async def test_upload_to_pdf_keeps_everything_once(mongo_db, monkeypatch):
    seen = []

    class Model:
        async def ainvoke(self, messages):
            seen.append(messages[-1].content)
            return SimpleNamespace(content=json.dumps(PARSED), usage_metadata=None)

    async def pick(*a, **k):
        return SimpleNamespace(llm=Model(), provider="fake", model="fake")

    monkeypatch.setattr(cv_parser, "pick_llm", pick)
    me = {"_id": ObjectId(), "email": "zoe@example.com"}
    await mongo_db.users.insert_one(dict(me))
    app = FastAPI()
    app.include_router(cv_routes.router)
    app.dependency_overrides[get_current_user] = lambda: me
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        r = await client.post(
            "/cv/upload", files={"file": ("cv.txt", CV_TEXT.encode())}
        )
    assert r.status_code == 201, r.text
    assert "2018 - 2022" in seen[0] and "Zoë Ó Briain" in seen[0]

    user = await mongo_db.users.find_one({"_id": me["_id"]})
    assert user["cv"]["structured"]["phone"] == "+353 87 123 4567"
    pdf, _ = pdf_compile.compile_tex_to_pdf(bp.personalize_boilerplate(user))
    with fitz.open(stream=pdf, filetype="pdf") as doc:
        lines = [" ".join(x.split()) for p in doc for x in p.get_text().splitlines()]
        uris = [link.get("uri") for p in doc for link in p.get_links()]
    text = "\n".join(lines)

    once = [
        "Zoë Ó Briain",
        "AWS Solutions Architect",
        "Gaeilge",
        "riley.dev/#/weatherly",
    ]
    once += [bullet for *_, bullet in JOBS]
    for wanted in once:
        assert text.count(wanted) == 1, wanted
    for title, *_ in JOBS:
        assert lines.count(title) == 1, title
    for dates in ("2018–2022", "2022–Present", "2017–2018"):
        assert text.count(dates) == 1, dates
    assert lines.count("Acme") == 2  # none invented for the freelance job
    assert "None" not in text
    assert "Replace with" not in text and "Summary" not in lines  # no summary written
    assert LINK in uris
