"""The same posting is listed once, and two different jobs are never merged."""

import pytest
from httpx import ASGITransport, AsyncClient

from routes.jobs import _dedupe_and_format_jobs
from services.job_dedup import content_fingerprint, hash_url, insert_job_if_new

TEXT = "Build billing services in Python for hospitals, with on-call every sixth week. "
AD = TEXT * 6
OTHER_AD = "Design trading screens in React for a team of nine people in finance. " * 6


def _doc(url, title="Backend Engineer", company="Acme", location="Berlin", text=AD):
    return {
        "crawled_by": "u1",
        "url": url,
        "url_hash": hash_url(url),
        "content_fingerprint": content_fingerprint(title, company, location),
        "title": title,
        "company": company,
        "location": location,
        "full_text": text,
    }


async def _stored(db, *docs):
    return [await insert_job_if_new(db, d) for d in docs]


def _pair(a: dict, b: dict):
    return _doc("https://a.example/1", **a), _doc("https://b.example/2", **b)


# ── one job, written in two ways ────────────────────────────────────────────

SAME = [
    # a board's short name and the full one
    ({"company": "sarvam"}, {"company": "Sarvam AI"}),
    ({"company": "openai"}, {"company": "Open AI"}),
    # the same city, written with a district or a work mode
    ({"location": "Dublin, Ireland"}, {"location": "Dublin 2, Ireland"}),
    ({"location": "Berlin"}, {"location": "Berlin (Remote)"}),
    ({"location": "Zürich, Switzerland"}, {"location": "Zurich"}),
    # one site leaves the employer out
    ({"company": ""}, {"company": "Acme"}),
    # spacing and punctuation of the text differ between sites
    ({"company": "acme"}, {"company": "Acme Labs", "text": AD.replace(". ", ".\n\n")}),
]


@pytest.mark.anyio
@pytest.mark.parametrize("a,b", SAME)
async def test_the_same_posting_in_other_words_is_stored_once(mongo_db, a, b):
    assert await _stored(mongo_db, *_pair(a, b)) == [True, False]


@pytest.mark.parametrize("a,b", SAME)
def test_copies_already_stored_are_listed_once(a, b):
    assert len(_listed(*_pair(a, b))) == 1


@pytest.mark.parametrize(
    "a,b",
    [
        ("https://jobs.lever.co/acme/12ab", "https://jobs.lever.co/acme/12ab/apply"),
        (
            "https://jobs.lever.co/acme/12ab",
            "https://jobs.lever.co/acme/12ab?lever-source=LinkedIn",
        ),
        (
            "https://jobs.ashbyhq.com/acme/12ab",
            "https://jobs.ashbyhq.com/acme/12ab/application",
        ),
        (
            "https://boards.greenhouse.io/acme/jobs/7",
            "https://job-boards.greenhouse.io/acme/jobs/7?gh_src=x1",
        ),
    ],
)
def test_the_apply_page_of_a_board_job_is_the_same_link(a, b):
    assert hash_url(a) == hash_url(b)


# ── two jobs that only look alike ───────────────────────────────────────────

DIFFERENT = [
    ({"title": "C++ Developer"}, {"title": "C# Developer"}),
    ({"title": "C Developer"}, {"title": "C++ Developer"}),
    ({"title": "مهندس برمجيات"}, {"title": "محاسب"}),
    # no employer named: only the text can tell
    ({"company": ""}, {"company": "", "text": OTHER_AD}),
    ({"company": ""}, {"company": "Acme", "text": OTHER_AD}),
    # one ad posted in two cities is two jobs, whatever the text says
    ({"location": "Berlin"}, {"location": "Munich"}),
    ({"location": "Dublin 2"}, {"location": "Dublin 4"}),
    ({"location": "Dublin, Ireland"}, {"location": "Dublin, OH"}),
    ({"location": "Dublin"}, {"location": "Dublin, Ohio, United States"}),
    ({"location": "Remote, US"}, {"location": "Remote, Ireland"}),
    ({"location": "Berlin, Germany"}, {"location": "Germany"}),
    # one template used by two employers
    ({"company": "Harbour Dental"}, {"company": "Castle Dental"}),
    # a short text proves nothing
    ({"company": "acme", "text": "Apply now."}, {"company": "Acme Labs", "text": "Apply now."}),
]  # fmt: skip


@pytest.mark.anyio
@pytest.mark.parametrize("a,b", DIFFERENT)
async def test_two_different_jobs_are_both_stored(mongo_db, a, b):
    assert await _stored(mongo_db, *_pair(a, b)) == [True, True]


@pytest.mark.parametrize("a,b", DIFFERENT)
def test_two_different_jobs_are_both_listed(a, b):
    assert len(_listed(*_pair(a, b))) == 2


def test_country_codes_do_not_hide_a_copy():
    a, b = _pair({"location": "Berlin, DE", "text": ""}, {"location": "Berlin"})
    assert len(_listed(a, b)) == 1


# ── the list ────────────────────────────────────────────────────────────────


def _listed(*docs, **state):
    jobs = [{**d, "_id": f"id{i}"} for i, d in enumerate(docs)]
    for i, extra in state.items():
        jobs[int(i[1:])].update(extra)
    return _dedupe_and_format_jobs(
        jobs, "u1", score_min=0, score_max=10, rating="all", status=None,
        source=None, q=None,
    )  # fmt: skip


def test_the_copy_you_applied_to_is_the_one_that_stays():
    a, b = _pair({}, {})
    rows = _listed(a, b, j1={"status_u1": "APPLIED"})
    assert [r["id"] for r in rows] == ["id1"]


# ── adding a job by hand ────────────────────────────────────────────────────


@pytest.fixture
async def client(mongo_db, monkeypatch):
    from deps import get_current_user
    from main import app
    from routes import jobs

    res = await mongo_db.users.insert_one({"email": "u@example.com"})
    user = await mongo_db.users.find_one({"_id": res.inserted_id})

    async def rate(*a, **k):
        return {"score": 5, "verdict": "OK"}

    monkeypatch.setattr(jobs, "rate_job_for_user", rate)
    app.dependency_overrides[get_current_user] = lambda: user
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as c:
        c.uid = str(user["_id"])
        yield c
    app.dependency_overrides.clear()


def _paste(location, url=""):
    return {
        "title": "Data Engineer",
        "company": "Globex",
        "location": location,
        "url": url,
        "jd_text": AD,
    }


@pytest.mark.anyio
@pytest.mark.parametrize("links", [True, False])
async def test_the_same_role_in_a_second_city_can_be_pasted(client, links):
    urls = ["https://g.example/1", "https://g.example/2"] if links else ["", ""]
    for city, url in zip(("Berlin", "London"), urls):
        res = await client.post("/jobs/manual", json=_paste(city, url))
        assert res.status_code == 200
    again = await client.post(
        "/jobs/manual", json=_paste("Berlin", urls[0] and "https://g.example/3")
    )
    assert again.status_code == 409


@pytest.mark.anyio
async def test_pasting_a_job_a_search_already_found_is_noticed(client, mongo_db):
    found = _doc(
        "https://found.example/9", "Data Engineer", "Globex", "Berlin, Germany"
    )
    await mongo_db.jobs.insert_one({**found, "crawled_by": client.uid})
    res = await client.post("/jobs/manual", json=_paste("Berlin"))
    assert res.status_code == 409
