"""#2: year ranges in a CV were masked as phone numbers, so the model never saw the job dates
and "2018 - 2022" could be printed as the phone number."""

import json
import re
from types import SimpleNamespace

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from deps import get_current_user
from routes import cv as cv_routes
from services import cv_parser
from services.cv_latex_boilerplate import _contact_line

RANGES = [
    "2018 - 2022",
    "2014-2018",
    "01/2012 - 03/2015",
    "03.2009 - 11.2011",
    "2007-09-01 - 2008-06-30",
    "( 2005 - 2007 )",
    "2003  -  2004",
]

CV = """RILEY TESTER
Cork, Ireland  |  riley@example.com

EXPERIENCE
Senior Engineer\tNorthwind\t2018 - 2022
- Built APIs
Engineer, Contoso
01/2012 - 03/2015
Analyst | Initech | 03.2009 - 11.2011
Intern, Umbrella, 2007-09-01 - 2008-06-30
Tutor ( 2005 - 2007 )
Volunteer 2003  -  2004

EDUCATION
BSc Computer Science 2014-2018 3.85
2014 2018
"""


class EchoModel:
    """Like a real model, it can only report what reached it."""

    model = "fake"

    async def ainvoke(self, messages):
        self.seen = messages[-1].content
        return SimpleNamespace(
            content=json.dumps({"name": "Riley Tester", "skills": ["Python"]})
        )


@pytest.fixture
def model(monkeypatch):
    fake = EchoModel()

    async def pick(*a, **k):
        return SimpleNamespace(llm=fake, provider="fake", model="fake")

    async def nothing(*a, **k):
        return None

    monkeypatch.setattr(cv_parser, "pick_llm", pick)
    monkeypatch.setattr(cv_parser, "record_from_llm_response", nothing)
    return fake


async def _upload(mongo_db, text):
    uid = ObjectId()
    await mongo_db.users.insert_one({"_id": uid, "email": "r@example.com"})

    async def current():
        return await mongo_db.users.find_one({"_id": uid})

    app = FastAPI()
    app.include_router(cv_routes.router)
    app.dependency_overrides[get_current_user] = current
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as c:
        r = await c.post(
            "/cv/upload", files={"file": ("cv.txt", text.encode(), "text/plain")}
        )
    assert r.status_code == 201, r.text
    return await current()


@pytest.mark.anyio
async def test_the_model_gets_every_date_range_and_no_phone_is_made_of_years(
    mongo_db, model
):
    user = await _upload(mongo_db, CV)
    assert [r for r in RANGES + ["2014 2018"] if r not in model.seen] == []
    assert user["cv"]["structured"]["phone"] is None
    assert not re.search(r"(19|20)\d\d", _contact_line(user))


@pytest.mark.anyio
@pytest.mark.parametrize(
    "phone",
    [
        "+353 87 123 4567",
        "087-123-4567",
        "(087) 123 4567",
        "+1 (415) 555.0132",
        "0871234567",
        "087 1999 2000",  # year-like groups, still a phone
        "+44 20 2019 2022",
    ],
)
async def test_a_real_phone_is_still_masked_and_printed(mongo_db, model, phone):
    # The dates come first, so the old code stored them as the phone number.
    user = await _upload(mongo_db, f"Riley\nEngineer 2018 - 2022\nMobile: {phone}\n")
    assert phone.lstrip("(") not in model.seen and "[REDACTED_PHONE]" in model.seen
    assert "2018 - 2022" in model.seen
    assert user["cv"]["structured"]["phone"].lstrip("(") == phone.lstrip("(")
