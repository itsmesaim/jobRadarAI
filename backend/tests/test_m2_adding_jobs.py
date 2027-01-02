"""Batch M2: adding jobs and job text (#56, #58, #59, #62, #64 to #69, #78).
No network: pages come from a fake transport, and no model is called."""

# ruff: noqa: F811 (the imported "client" fixture)
import ipaddress
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi import HTTPException

from services import url_fetch
from services.jd_extract import extract_fields
from services.job_age import parse_closing_date
from services.job_dedup import _hash_parts, hash_url, insert_job_if_new
from tests.test_one_listing_per_job import AD, OTHER_AD, _doc, client  # noqa: F401

# ── #56: ids in "ref", "source" and the fragment ────────────────────────────


@pytest.mark.parametrize(
    "a,b",
    [
        ("https://nhs.example/apply?ref=1001", "https://nhs.example/apply?ref=1002"),
        ("https://x.example/job?source=J-7", "https://x.example/job?source=J-8"),
        ("https://acme.com/careers#/job/1", "https://acme.com/careers#/job/2"),
        ("https://acme.com/careers#/porter", "https://acme.com/careers#/nurse"),
        ("https://acme.com/careers#job-1", "https://acme.com/careers#job-2"),
        ("https://x.example/j/aBc", "https://x.example/j/AbC"),
        ("https://x.example/j?id=aBc", "https://x.example/j?id=AbC"),
    ],
)
def test_links_that_differ_by_their_id_are_two_jobs(a, b):
    assert hash_url(a) != hash_url(b)


@pytest.mark.parametrize(
    "extra",
    [
        "?ref=linkedin",
        "?source=feed",
        "?utm_source=mail2",
        "?gh_src=a1b2",
        "#apply",
        "#:~:text=Senior%20Engineer%202",
    ],
)
def test_tracking_parts_of_a_link_are_still_ignored(extra):
    url = "https://x.example/jobs/Dev-7"
    assert hash_url(url + extra) == hash_url(url)


@pytest.mark.anyio
async def test_two_jobs_known_by_ref_can_both_be_pasted(client):
    for n, title in ((1001, "Nurse"), (1002, "Porter")):
        res = await client.post(
            "/jobs/manual",
            json={
                "title": title,
                "company": "Trust",
                "url": f"https://nhs.example/apply?ref={n}",
                "jd_text": AD if n == 1001 else OTHER_AD,
            },
        )
        assert res.status_code == 200, res.text


def _stored_before(url, **fields):
    """A job saved when the whole link was lowercased and ref and fragment were dropped."""
    old = url.lower().split("#")[0].split("?ref=")[0]
    return {**_doc(url, **fields), "url_hash": _hash_parts(old)}


@pytest.mark.anyio
async def test_a_job_saved_under_the_old_link_rule_is_still_found(mongo_db):
    url = "https://acme.wd1.example/en-US/Job/R7?ref=1001"
    await mongo_db.jobs.insert_one(_stored_before(url, title="Nurse", text="old"))
    again = _doc(url, title="Nurse (Nights)", text="new")
    assert await insert_job_if_new(mongo_db, again) is False


@pytest.mark.anyio
async def test_the_old_link_rule_does_not_hide_another_job(mongo_db):
    base = "https://nhs.example/apply?ref="
    await mongo_db.jobs.insert_one(_stored_before(base + "1001", title="Nurse"))
    other = _doc(base + "1002", title="Porter", text=OTHER_AD)
    assert await insert_job_if_new(mongo_db, other) is True


# ── #58: hidden jobs stay away after the clean-up ───────────────────────────


@pytest.mark.anyio
async def test_a_hidden_job_does_not_come_back_after_old_listings_cleanup(
    client, mongo_db
):
    doc = {**_doc("https://b.example/1"), "crawled_by": client.uid}
    old = datetime.now(timezone.utc) - timedelta(days=60)
    await mongo_db.jobs.insert_one({**doc, "crawled_at": old})
    job = await mongo_db.jobs.find_one({})
    assert (await client.delete(f"/jobs/{job['_id']}")).status_code == 200
    res = await client.request("DELETE", "/jobs/cleanup", json={"filter_type": "old"})
    assert res.json()["deleted"] == 0
    assert await insert_job_if_new(mongo_db, dict(doc)) is False
    assert (await client.get("/jobs")).json()["jobs"] == []


# ── #59: closing dates by country ───────────────────────────────────────────

FEB_1 = datetime(2027, 2, 1, 23, 59, 59, tzinfo=timezone.utc)
JAN_2 = datetime(2027, 1, 2, 23, 59, 59, tzinfo=timezone.utc)
FEB_25 = datetime(2027, 2, 25, 23, 59, 59, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    "date,location,expected",
    [
        ("02/01/2027", "Austin, TX", FEB_1),
        ("02/01/2027", "Remote, United States", FEB_1),
        ("02/01/2027", "Dublin, Ireland", JAN_2),
        ("02/01/2027", "London", JAN_2),
        # not surely the US: day first, as before
        ("02/01/2027", "", JAN_2),
        ("02/01/2027", "Remote", JAN_2),
        ("02/01/2027", "Leeds", JAN_2),
        ("02/01/2027", "New York or London", JAN_2),
        ("02/01/2027", "Remote, US or Canada", JAN_2),
        ("02/01/2027", "Toronto, Canada", JAN_2),
        ("02/01/2027", "Cambridge, CA", JAN_2),
        ("02/01/2027", "Burlington, CA", JAN_2),
        ("02/01/2027", "Catania, CT", JAN_2),
        ("02/01/2027", "Boston, MA", JAN_2),
        ("02/01/2027", "Atlanta, Georgia", JAN_2),
        ("02/01/2027", "Bogota, CO", JAN_2),
        ("02/01/2027", "Boston, MA, USA", FEB_1),
        ("02/01/2027", "Smalltown, CO, USA", FEB_1),
        # a state code alone is never the US, only a name is
        ("02/01/2027", "Columbus, OH", JAN_2),
        ("02/01/2027", "Houston, TX", JAN_2),
        ("02/01/2027", "Albany, NY", JAN_2),
        ("02/01/2027", "Remote, US", JAN_2),
        ("02/01/2027", "Portland, Oregon", FEB_1),
        ("02/01/2027", "Seattle, WA", FEB_1),
        ("02/01/2027", "Columbus, OH, USA", FEB_1),
        ("02/01/2027", "Dallas, Texas", FEB_1),
        ("02/25/2027", "Austin, TX", FEB_25),
        ("02/25/2027", "", None),
        ("25/02/2027", "Austin, TX", FEB_25),
        ("02.01.2027", "Berlin, DE", JAN_2),  # dots are never month first
        ("1 February 2027", "", FEB_1),
    ],
)
def test_closing_date_follows_the_country(date, location, expected):
    text = f"Application deadline: {date}"
    assert parse_closing_date(text, location) == expected


@pytest.mark.anyio
@pytest.mark.parametrize("way", ["search", "add", "paste over"])
async def test_every_way_in_reads_the_closing_date_by_country(client, mongo_db, way):
    text = AD + " Application deadline: 02/01/2027"
    if way == "add":
        body = {"title": "Dev", "company": "A", "location": "Austin, TX"}
        await client.post("/jobs/manual", json={**body, "jd_text": text})
    else:
        doc = _doc("https://a.example/1", location="Austin, TX", text=text)
        doc["crawled_by"] = client.uid
        if way == "paste over":
            doc["full_text"] = "stub"
        await insert_job_if_new(mongo_db, doc)
        job = await mongo_db.jobs.find_one({})
        if way == "paste over":
            url = f"/jobs/{job['_id']}/description"
            await client.post(url, json={"jd_text": text})
    job = await mongo_db.jobs.find_one({})
    assert job["closes_at"].replace(tzinfo=timezone.utc) == FEB_1


# ── #62: the full text can replace a stub ───────────────────────────────────


async def _stub(db, uid, **fields):
    doc = {**_doc("https://s.example/1", text="Backend role. Apply."), **fields}
    await db.jobs.insert_one({**doc, "crawled_by": uid})
    return await db.jobs.find_one({})


def _full(**fields):
    return {
        "title": "Backend Engineer",
        "company": "Acme",
        "location": "Berlin",
        "url": "https://s.example/1",
        "jd_text": AD,
        **fields,
    }


@pytest.mark.anyio
async def test_adding_the_full_text_of_a_stub_fills_it_in_and_scores_it(
    client, mongo_db
):
    stub = await _stub(
        mongo_db,
        client.uid,
        **{f"status_{client.uid}": "SAVED", "jd_embedding": [1.0]},
    )
    res = await client.post("/jobs/manual", json=_full())
    assert res.status_code == 200, res.text
    assert (res.json()["id"], res.json()["score"]) == (str(stub["_id"]), 5)
    job = await mongo_db.jobs.find_one({})
    assert await mongo_db.jobs.count_documents({}) == 1
    assert job["full_text"] == AD.strip() and "jd_embedding" not in job
    assert job[f"status_{client.uid}"] == "SAVED"
    assert job["ratings"][client.uid]["score"] == 5


@pytest.mark.anyio
async def test_a_hidden_stub_comes_back_when_its_full_text_is_added(client, mongo_db):
    await _stub(mongo_db, client.uid, **{f"hidden_{client.uid}": True})
    assert (await client.post("/jobs/manual", json=_full())).status_code == 200
    assert len((await client.get("/jobs")).json()["jobs"]) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("stored,pasted", [(AD, OTHER_AD), ("stub", "also a stub")])
async def test_a_stored_text_is_not_replaced_by_mistake(
    client, mongo_db, stored, pasted
):
    await _stub(mongo_db, client.uid, full_text=stored)
    res = await client.post("/jobs/manual", json=_full(jd_text=pasted))
    assert res.status_code == 409
    assert (await mongo_db.jobs.find_one({}))["full_text"] == stored


@pytest.mark.anyio
@pytest.mark.parametrize(
    "fields,wanted",
    [
        ({}, True),  # a stub
        ({"full_text": AD[:300] + "..."}, False),  # may be a writer's style
        ({"full_text": AD}, False),
        ({"full_text": AD, "said": "not enough"}, True),
    ],
)
async def test_the_job_page_knows_when_the_full_text_is_wanted(
    client, mongo_db, fields, wanted
):
    fields = dict(fields)
    if fields.pop("said", ""):
        fields["ratings"] = {client.uid: {"score": None, "insufficient_info": True}}
    job = await _stub(mongo_db, client.uid, **fields)
    body = (await client.get(f"/jobs/{job['_id']}")).json()
    assert body["needs_full_text"] is wanted


# ── #64, #65: the guessing is the older one again; labelled lines win ───────


@pytest.mark.parametrize(
    "line",
    [
        "Staff Nurse: ICU",
        "A Registered Nurse",
        "Barista wanted!",
        "We are hiring a Senior Backend Engineer",
    ],
)
def test_the_first_line_is_the_title_as_before(line):
    assert extract_fields(f"{line}\nMater Hospital\nDublin")["title"] == line
    labelled = extract_fields(f"{line}\nCompany: Mater Hospital\nDublin")
    assert (labelled["title"], labelled["company"]) == (line, "Mater Hospital")


# ── #66 to #69: reading a linked page ───────────────────────────────────────

BODY = "You build billing services in Python for hospitals. " * 12


@pytest.fixture
def page(monkeypatch):
    """fetch(html) reads that page as if it were on the web."""
    public = [ipaddress.ip_address("93.184.216.34")]
    monkeypatch.setattr(url_fetch, "_resolve_host_ips", lambda h: public)
    real = httpx.AsyncClient

    async def fetch(content, kind="text/html; charset=utf-8", moved_to=""):
        def answer(request):
            if moved_to and request.url.path != moved_to:
                return httpx.Response(302, headers={"location": moved_to})
            return httpx.Response(200, content=content, headers={"content-type": kind})

        transport = httpx.MockTransport(answer)
        monkeypatch.setattr(
            url_fetch.httpx, "AsyncClient", lambda **k: real(transport=transport, **k)
        )
        return await url_fetch.fetch_job_page_text("http://jobs.example/1")

    return fetch


def _posting(**fields):
    return {
        "@context": "https://schema.org",
        "@type": "JobPosting",
        "title": "Senior Python Engineer",
        "hiringOrganization": {"@type": "Organization", "name": "Northwind"},
        "jobLocation": {
            "@type": "Place",
            "address": {"addressLocality": "Dublin", "addressCountry": "IE"},
        },
        "description": f"<p>{BODY}</p><ul><li>Python</li><li>No sponsorship</li></ul>",
        "validThrough": "2099-02-01T00:00",
        **fields,
    }


def _ld(data, body="<div id=root></div>"):
    return (
        "<html><head><title>Careers</title>"
        f'<script type="application/ld+json">{json.dumps(data)}</script></head>'
        f"<body>{body}</body></html>"
    )


SHELL = (
    "<noscript>You need to enable JavaScript to run this app.</noscript><div id=root>"
    "</div><p>We use cookies to make this site work and to measure visits.</p>"
)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "data",
    [
        _posting(),
        [{"@type": "WebSite"}, _posting()],
        {"@graph": [{"@type": "Organization"}, _posting()]},
        _posting(**{"@type": ["JobPosting"]}),
        _posting(description=f"&lt;p&gt;{BODY}&lt;/p&gt;No sponsorship"),
        _posting(jobLocation=[_posting()["jobLocation"]], hiringOrganization="Northwind"),
    ],
)  # fmt: skip
async def test_a_script_built_page_is_read_from_its_job_data(page, data):
    got = await page(_ld(data, SHELL))
    assert (got["title"], got["company"]) == ("Senior Python Engineer", "Northwind")
    assert got["location"] == "Dublin, Ireland"
    assert BODY.strip() in got["text"] and "No sponsorship" in got["text"]
    assert "<" not in got["text"]
    assert parse_closing_date(got["text"]).date().isoformat() == "2099-02-01"


@pytest.mark.anyio
async def test_a_closing_date_already_past_does_not_hide_a_live_page(page):
    got = await page(_ld(_posting(validThrough="2020-01-01"), SHELL))
    assert parse_closing_date(got["text"]) is None


@pytest.mark.anyio
async def test_the_page_is_used_when_it_shows_more_than_its_data(page):
    """Pay or a visa line is often beside the description, not in it."""
    got = await page(_ld(_posting(), f"<p>{BODY}</p><aside>Pay 80k</aside>"))
    assert "Pay 80k" in got["text"]


@pytest.mark.anyio
@pytest.mark.parametrize("end", ["", "...", " " + "Great team here. " * 12 + "..."])
async def test_a_short_summary_in_the_data_does_not_replace_the_post(page, end):
    teaser = "You build billing services in Python for hospitals." + end
    got = await page(_ld(_posting(description=teaser), f"<p>{BODY}</p><p>Pay 80k</p>"))
    assert "Pay 80k" in got["text"] and got["company"] == "Northwind"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "broken",
    [
        "{not json",
        "null",
        "[1, [], null]",
        json.dumps({"@type": "JobPosting", "title": 7, "hiringOrganization": [1]}),
        "[" * 20000,
    ],
)
async def test_bad_job_data_falls_back_to_the_page(page, broken):
    got = await page(
        f'<script type="application/ld+json">{broken}</script><p>{BODY}</p>'
    )
    assert got["text"] == BODY.strip()


@pytest.mark.anyio
async def test_a_page_with_several_jobs_does_not_pick_one(page):
    data = [_posting(), _posting(title="Nurse")]
    got = await page(_ld(data, f"<p>{BODY}</p>"))
    assert got["company"] == "" and got["text"] == BODY.strip()


@pytest.mark.anyio
@pytest.mark.parametrize(
    "content,kind",
    [
        (b"%PDF-1.7\n" + b"\x01binary " * 900, "application/pdf"),
        (b"%PDF-1.7\n" + b"\x01binary " * 900, "text/html"),
        (b"PK\x03\x04" + b"word " * 900, "application/octet-stream"),
        (b"\x89PNG\r\n\x00\x01" + b"word " * 900, "image/png"),
    ],
)
async def test_a_file_is_not_a_job_description(page, content, kind):
    with pytest.raises(HTTPException) as no:
        await page(content, kind)
    assert no.value.status_code == 422 and "Paste" in no.value.detail


SIGN_IN = (
    "<h1>Sign in</h1><p>Sign in to see who you already know and read this job.</p>"
    "<form>Email <input name=e> Password <input type='password'></form>"
    "<p>Forgot password? New here? Join now and get hired by thousands of firms. "
    "By continuing you agree to the user agreement, privacy and cookie policy.</p>"
)


@pytest.mark.anyio
async def test_a_sign_in_page_is_not_a_job_description(page):
    from services.jd_text import enrich_jd_from_url

    with pytest.raises(HTTPException) as no:
        await page(SIGN_IN)
    assert no.value.status_code == 422 and "sign" in no.value.detail.lower()
    # the same fetch is used to fill in a thin saved job: nothing comes back
    assert await enrich_jd_from_url("http://jobs.example/1") is None


@pytest.mark.anyio
async def test_an_empty_page_is_not_called_a_sign_in_page(page):
    with pytest.raises(HTTPException) as no:
        await page("<div id=root></div>")
    assert "too little text" in no.value.detail


@pytest.mark.anyio
async def test_a_redirect_to_a_login_address_is_not_a_job_description(page):
    with pytest.raises(HTTPException):
        await page(SIGN_IN.replace("type='password'", ""), moved_to="/login")


@pytest.mark.anyio
async def test_a_job_page_with_a_sign_in_box_or_script_note_is_read(page):
    job = f"<article>{BODY * 4}</article>"
    assert BODY in (await page(SIGN_IN + SHELL + job))["text"]


MENU = (
    "<header>" + "<a>Jobs</a> <a>Companies</a> " * 12 + "</header><nav>Links</nav>"
    "<div id=root></div><footer>" + "Terms. Privacy. " * 20 + "</footer>"
)


@pytest.mark.anyio
@pytest.mark.parametrize("tag", ["article", "main", "div"])
async def test_menus_are_dropped_wherever_they_stand(page, tag):
    got = await page(f"<{tag}>{MENU}<p>{BODY}</p></{tag}>")
    assert got["text"] == got["guess_text"] == BODY.strip()
    with pytest.raises(HTTPException) as no:
        await page(f"<{tag}>{MENU}</{tag}>")
    assert "too little text" in no.value.detail


@pytest.mark.anyio
@pytest.mark.parametrize("tag", ["article", "main"])
async def test_a_big_menu_does_not_push_out_the_end_of_a_long_post(page, tag):
    menu = "<header>" + "Menu item. " * 300 + "</header>"
    got = await page(f"<{tag}>{menu}<p>{'word ' * 3800}LAST</p></{tag}>")
    assert got["text"].endswith("LAST") and not got["truncated"]


@pytest.mark.anyio
@pytest.mark.parametrize("step", ["brief", "apply-pack"])
@pytest.mark.parametrize("tag", ["article", "main"])
async def test_menu_text_never_replaces_a_saved_job(client, mongo_db, page, step, tag):
    """The brief and the pack look up the page of a job with too little text."""
    with pytest.raises(HTTPException):
        await page(f"<{tag}>{MENU}</{tag}>")  # from now on every link gives this page
    rating = {"score": 8, "verdict": "Good", "rated_at": "x"}
    mine = "Backend role in Berlin. Call Mary on 555."
    job = await _stub(
        mongo_db, client.uid, full_text=mine, ratings={client.uid: rating}
    )
    await client.get(f"/jobs/{job['_id']}/{step}")
    assert (await mongo_db.jobs.find_one({}))["full_text"] == mine


@pytest.mark.anyio
async def test_line_breaks_of_the_page_are_kept(page):
    got = await page(
        f"<h1>Data\n Engineer</h1><p>Location: Cork</p><ul><li>SQL<li>dbt</ul><p>{BODY}"
    )
    assert got["text"].splitlines()[:4] == [
        "Data Engineer",
        "Location: Cork",
        "SQL",
        "dbt",
    ]
    assert extract_fields(got["text"])["location"] == "Cork"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "content,kind",
    [
        (f"Data Engineer\nPay < 80k\n{BODY}", "text/plain"),
        (f"<pre>Data Engineer\nPay &lt; 80k\n{BODY}</pre>", "text/html"),
    ],
)
async def test_lines_of_plain_text_are_kept(page, content, kind):
    got = await page(content, kind)
    assert got["text"].splitlines()[:2] == ["Data Engineer", "Pay < 80k"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "title,wanted",
    [
        ("Staff Nurse | Your Healthcare Recruiter", "Staff Nurse"),
        ("Registered Nurse | HSE | Team Lead", "Registered Nurse"),
        ("Barista - Northwind", "Barista - Northwind"),
        ("Northwind | Senior Engineer", "Northwind"),
    ],
)
async def test_the_title_of_a_linked_page_is_its_first_part(page, title, wanted):
    got = await page(f"<title>{title}</title><h1>Careers</h1><p>{BODY}</p>")
    assert got["title"] == wanted
    assert got["page_title"] == title


@pytest.mark.anyio
async def test_a_page_keeps_its_own_text_beside_its_data(page):
    """A thin page may hold the one line that matters, and a long post in the data must
    not push the page out when the text is cut."""
    thin = "Call Mary on 555 to apply. No visa sponsorship is offered for this job here, sorry."
    got = await page(_ld(_posting(), f"<p>{thin}</p>"))
    assert got["text"].endswith(thin) and BODY.strip() in got["text"]
    shown = "We run clinics in Cork. " * 250 + "Night shifts only."
    got = await page(_ld(_posting(description=BODY * 40), f"<p>{shown}</p>"))
    assert got["truncated"] and "Night shifts only." in got["text"]


# ── #78: the work-rights note reaches the user ──────────────────────────────


@pytest.mark.anyio
async def test_adding_a_job_answers_with_its_work_rights_note(client, monkeypatch):
    from routes import jobs

    async def rate(*a, **k):
        return {"score": 8, "verdict": "Good", "work_rights_note": "Check it."}

    monkeypatch.setattr(jobs, "rate_job_for_user", rate)
    res = await client.post("/jobs/manual", json=_full())
    assert res.json()["work_rights_note"] == "Check it."


# ── #69: the free rules fill in what the page's own data leaves out ─────────


PERKS = (
    "<title>Staff Nurse</title><h1>Staff Nurse</h1><p>You care for patients.</p><ul>"
    "<li>Employer-paid health insurance<li>Company: car and phone<li>Location-based pay"
    "<li>Role - varied and busy<li>Pay \u20ac50,000</ul><h2>About Us</h2>"
    f"<p>{BODY}</p>"
)


async def _link(client, monkeypatch, got):
    from core import rate_limit
    from routes import jobs

    async def fetched(url):
        return dict(got)

    rate_limit._hits.clear()
    monkeypatch.setattr(jobs, "fetch_job_page_text", fetched)
    return (
        await client.post("/jobs/fetch-url", json={"url": "https://a.example/1"})
    ).json()


@pytest.mark.anyio
async def test_a_bullet_of_a_linked_page_is_not_its_company(client, page, monkeypatch):
    got = await _link(client, monkeypatch, await page(PERKS))
    assert (got["title"], got["company"], got["location"]) == ("Staff Nurse", "", "")
    assert got["salary_text"] == "\u20ac50,000"
    assert "\nEmployer-paid health insurance\n" in got["text"]


@pytest.mark.anyio
@pytest.mark.parametrize("way", ["add", "fill a stub", "fetched later"])
async def test_a_bullet_of_a_linked_page_never_replaces_the_saved_company(
    client, mongo_db, page, way
):
    from routes.jobs import _store_fetched_text
    from services.jd_extract import posting_company

    got = await page(PERKS)
    text = got["text"]
    if way != "add":
        await _stub(mongo_db, client.uid)
    if way == "fetched later":
        job = await mongo_db.jobs.find_one({})
        await _store_fetched_text(mongo_db, job, client.uid, got)
    else:
        res = await client.post(
            "/jobs/manual", json=_full(jd_text=text, guess_text=got["guess_text"])
        )
        assert res.status_code == 200, res.text
    job = await mongo_db.jobs.find_one({})
    assert "\nEmployer-paid health insurance\n" in job["full_text"]
    assert posting_company(job) == "Acme"


@pytest.mark.anyio
async def test_text_pasted_over_a_page_is_read_by_its_lines(client, mongo_db, page):
    from services.jd_extract import posting_company

    got = await page(PERKS)
    body = _full(jd_text=got["text"], guess_text=got["guess_text"])
    job = (await client.post("/jobs/manual", json=body)).json()
    pasted = f"Nurse\nCompany: Mater Hospital\n{BODY}"
    await client.post(f"/jobs/{job['id']}/description", json={"jd_text": pasted})
    assert posting_company(await mongo_db.jobs.find_one({})) == "Mater Hospital"


SAYS = "malomatia is a leading technology company."


@pytest.mark.anyio
@pytest.mark.parametrize(
    "html",
    [
        f"<main><header><h1>Nurse</h1></header><p>{SAYS}</p><p>{BODY}</p></main>",
        f"<article><header>Nurse<nav>x</nav></header>{SAYS}<p>{BODY}</p></article>",
        # the closing date and the description of the data are shown, not guessed from
        _ld(_posting(description=""), f"<p>{SAYS}</p><p>{BODY}</p>"),
        _ld(_posting(description="<p>Acme is a big bank.</p>" * 20), f"{SAYS} {BODY}"),
    ],
)
async def test_the_guessing_gets_the_page_as_the_committed_code_gave_it(page, html):
    got = await page(html)
    assert got["guess_text"] == f"{SAYS} {BODY}".strip()
    assert extract_fields(got["guess_text"])["company"] == "malomatia"
    for block in got["unread"]:
        assert f"\n{block}\n" in f"\n{got['text']}\n"


@pytest.mark.anyio
async def test_the_data_is_guessed_from_when_the_page_has_hardly_any_text(page):
    got = await page(_ld(_posting(description=f"<p>{SAYS}</p><p>{BODY}</p>"), SHELL))
    assert extract_fields(got["guess_text"])["company"] == "malomatia"


@pytest.mark.anyio
async def test_a_header_inside_a_dropped_menu_leaves_the_rest_alone(page):
    got = await page(
        f"<header><article><header>Ad</header></article></header><p>{BODY}</p>"
    )
    assert got["guess_text"] == got["text"] == BODY.strip()


# ── found by the review: text, packs, freezes, refused pages ────────────────


@pytest.mark.anyio
@pytest.mark.parametrize(
    "other",
    [
        {"title": "Porter"},
        {"company": "Other Ltd"},
        {"company": ""},
        {"location": "Munich"},
    ],
)
async def test_another_job_behind_the_same_link_does_not_take_the_text(
    client, mongo_db, other
):
    await _stub(mongo_db, client.uid, full_text="Call Mary on Monday.")
    res = await client.post("/jobs/manual", json=_full(**other))
    assert res.status_code == 409
    assert (await mongo_db.jobs.find_one({}))["full_text"] == "Call Mary on Monday."


@pytest.mark.anyio
async def test_a_complete_post_that_ends_in_dots_is_never_replaced(client, mongo_db):
    mine = AD[:400] + " and much more to come..."
    await _stub(mongo_db, client.uid, full_text=mine)
    assert (await client.post("/jobs/manual", json=_full())).status_code == 409
    assert (await mongo_db.jobs.find_one({}))["full_text"] == mine


@pytest.mark.anyio
async def test_the_users_own_short_note_is_kept_beside_the_full_text(client, mongo_db):
    note = "Call Mary on Monday."
    await _stub(mongo_db, client.uid, full_text=note, source="manual")
    assert (await client.post("/jobs/manual", json=_full())).status_code == 200
    text = (await mongo_db.jobs.find_one({}))["full_text"]
    assert text.startswith(AD.strip()) and text.endswith(note)


@pytest.mark.anyio
async def test_adding_or_pasting_text_never_deletes_a_pack(client, mongo_db):
    pack = {"content": {"edited": "by me"}, "rated_at": "x"}
    rating = {"score": None, "insufficient_info": True, "rated_at": "x"}
    job = await _stub(
        mongo_db,
        client.uid,
        apply_pack_cache={client.uid: pack},
        ratings={client.uid: rating},
    )
    assert (await client.post("/jobs/manual", json=_full())).status_code == 409
    url = f"/jobs/{job['_id']}/description"
    assert (await client.post(url, json={"jd_text": AD})).status_code == 200
    now = await mongo_db.jobs.find_one({})
    assert now["full_text"] == AD.strip()
    assert now["apply_pack_cache"][client.uid] == pack
    assert (await client.get(f"/jobs/{job['_id']}")).json()["apply_pack_ready"]


_MANY = 512_000
HOSTILE = {
    "article h1": "<article><h1>" * (_MANY // 13),
    "main h1 closed": "<main><h1>x</h1>" * (_MANY // 16),
    "pre h1": "<pre><h1>" * (_MANY // 9),
    "noscript": "<noscript>x" * (_MANY // 11),
    "svg title": "<svg><title>" * (_MANY // 12),
    "many graphs": '<script type="application/ld+json">['
    + ",".join(['{"@graph":[1]}'] * 33_000)
    + "]</script>",
    "one big graph": '<script type="application/ld+json">{"@graph":['
    + ",".join(['{"@type":"JobPosting"}'] * 20_000)
    + "]}</script>",
    "sign in": "<p>sign in " * (_MANY // 11),
    "dashes": "email " + "-" * _MANY,
    "description": '<script type="application/ld+json">'
    + json.dumps({"@type": "JobPosting", "description": "<article><h1>" * 30_000})
    + "</script>",
}


@pytest.mark.anyio
@pytest.mark.parametrize("name", HOSTILE)
async def test_a_hostile_page_is_read_quickly(page, name):
    import time

    start = time.process_time()
    try:
        await page(HOSTILE[name] + f"<p>{BODY}</p>")
    except HTTPException:
        pass
    assert time.process_time() - start < 5  # was 20 to 35 seconds


def test_many_about_headings_are_read_quickly():
    from tests.test_freezing import _quick

    _quick(extract_fields, "About Acme\n" * 1800)
    _quick(extract_fields, "".join(f"About Acme{n}\n" for n in range(1500)))


@pytest.mark.anyio
async def test_pages_and_pastes_are_read_off_the_main_loop(client, page, monkeypatch):
    import threading

    from core import rate_limit
    from routes import jobs

    rate_limit._hits.clear()
    on_main = {}

    def watch(module, name):
        real = getattr(module, name)

        def spy(*a):
            on_main.setdefault(name, set()).add(
                threading.current_thread() is threading.main_thread()
            )
            return real(*a)

        monkeypatch.setattr(module, name, spy)

    watch(url_fetch, "_read")
    watch(jobs, "extract_fields")
    got = await page(_ld(_posting()))

    async def fetched(url):
        return got

    monkeypatch.setattr(jobs, "fetch_job_page_text", fetched)
    await client.post("/jobs/fetch-url", json={"url": "https://a.example/1"})
    await client.post("/jobs/parse-text", json={"text": "Nurse at Acme"})
    assert on_main == {"_read": {False}, "extract_fields": {False}}


AD_SHORT = (
    "Cafe Uno in Cork needs a barista for weekends. You make coffee and serve guests. "
) * 7


@pytest.mark.anyio
@pytest.mark.parametrize(
    "extra",
    [
        "<div><h2>Log in</h2><form>Email <input type=password></form></div>",
        "<div><h1>Log in</h1><form>Email <input type=password></form></div>",
        "<noscript>Please enable JavaScript for the best experience.</noscript>",
        "Please enable JavaScript for the best experience.",
    ],
)
async def test_a_good_short_ad_is_read(page, extra):
    for html in (
        f"<title>Barista</title>{extra}<main>{AD_SHORT}</main>",
        f"<title>Barista</title><main>{AD_SHORT} {extra}</main>",
        f"<title>Barista - Log in to apply</title>{extra}<main>{AD_SHORT}</main>",
        f"{extra}<main>{AD_SHORT}</main>",
    ):
        assert AD_SHORT.strip() in (await page(html))["text"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "extra",
    ["<p>Please enable JavaScript.</p>", "<p>Log in</p><input type=password>"],
)
async def test_a_very_short_ad_is_read(page, extra):
    ad = "Cafe Uno in Cork needs a barista for weekends. Pay is 15 an hour. Call Mary today."
    assert ad in (await page(f"<title>Log in</title>{extra}<p>{ad}</p>"))["text"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "html",
    [
        "<job-page><template shadowrootmode=open><p>{}</p></template></job-page>",
        "<noscript><p>{}</p></noscript>",
    ],
)
async def test_a_post_inside_template_or_noscript_is_read(page, html):
    assert BODY.strip() in (await page(html.format(BODY)))["text"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "kind",
    ["application/xml", "application/xhtml+xml", "", "application/octet-stream"],
)
async def test_page_types_read_before_are_still_read(page, kind):
    assert BODY.strip() in (await page(f"<p>{BODY}</p>", kind))["text"]
    text = f"%PDF guide for nurses. {BODY}"
    assert (await page(text, "text/plain"))["text"].startswith("%PDF guide")


@pytest.mark.anyio
async def test_an_ad_under_an_address_with_login_in_it_is_read(page):
    html = f"<title>Barista</title><main>{AD_SHORT}</main>"
    assert (await page(html, moved_to="/careers/login/barista-9"))["text"]


@pytest.mark.anyio
async def test_a_summary_in_other_words_never_replaces_the_post(page):
    summary = "Join us as an engineer and help hospitals pay their bills on time. " * 5
    post = BODY * 4
    got = await page(_ld(_posting(description=summary), f"<main>{post}</main>"))
    assert post.strip() in got["text"] and got["company"] == "Northwind"
