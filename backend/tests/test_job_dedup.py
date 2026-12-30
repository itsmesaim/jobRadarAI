"""Job dedup: the same listing pulled by Jooble, Indeed (jobsapi) and ATS boards
must be stored once per user. services/job_dedup.py checks the URL hash first,
then a title+company+location fingerprint (for boards that use different
apply URLs for the same job).
"""

import pytest

from services.job_dedup import (
    content_fingerprint,
    find_duplicate_job,
    hash_url,
    normalize_url,
)

GH = "https://boards.greenhouse.io/acme/jobs/123"


# ── URL hash (pure) ─────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "variant",
    [
        GH + "?utm_source=jooble&utm_medium=cpc",
        GH + "?gclid=abc",
        GH + "/",
        GH + "#apply",
        "HTTPS://Boards.Greenhouse.io/acme/jobs/123",
        GH + "?ref=indeed&source=feed&trk=x",
    ],
)
def test_tracking_and_trivial_url_variants_share_hash(variant):
    assert hash_url(variant) == hash_url(GH)


def test_param_order_does_not_matter():
    assert hash_url("https://x.com/job?id=1&loc=de") == hash_url(
        "https://x.com/job?loc=de&id=1"
    )


def test_real_job_id_param_is_kept():
    a = "https://jobs.example.com/view?jk=111"
    b = "https://jobs.example.com/view?jk=222"
    assert hash_url(a) != hash_url(b)
    assert "jk=111" in normalize_url(a)


def test_different_jobs_on_same_board_differ():
    assert hash_url(GH) != hash_url("https://boards.greenhouse.io/acme/jobs/124")


# ── content fingerprint (pure) ──────────────────────────────────────────────


def test_fingerprint_ignores_case_and_punctuation():
    assert content_fingerprint("Senior Python Developer (m/w/d)", "ACME", "Berlin") == (
        content_fingerprint("senior python developer m w d", "acme", "berlin")
    )


def test_fingerprint_separates_different_roles():
    assert content_fingerprint("Backend Engineer", "Acme", "Berlin") != (
        content_fingerprint("Frontend Engineer", "Acme", "Berlin")
    )


# ── against MongoDB: cross-scraper duplicates ───────────────────────────────


async def _store(db, user_id, url, title, company, location, source):
    await db.jobs.insert_one(
        {
            "crawled_by": user_id,
            "url": url,
            "url_hash": hash_url(url),
            "content_fingerprint": content_fingerprint(title, company, location),
            "title": title,
            "company": company,
            "location": location,
            "source": source,
        }
    )


@pytest.mark.anyio
async def test_same_url_from_second_scraper_is_duplicate(mongo_db):
    await _store(mongo_db, "u1", GH, "Backend Engineer", "Acme", "Berlin", "ats")
    dup = await find_duplicate_job(
        mongo_db,
        user_id="u1",
        url=GH + "?utm_source=jooble",
        title="Backend Engineer",
        company="Acme",
        location="Berlin",
    )
    assert dup and dup["source"] == "ats"


@pytest.mark.anyio
async def test_different_urls_same_listing_is_duplicate(mongo_db):
    """Jooble and Indeed give different apply URLs for one job."""
    await _store(
        mongo_db,
        "u1",
        "https://jooble.org/desc/1",
        "Backend Engineer",
        "Acme",
        "Berlin",
        "jooble",
    )
    dup = await find_duplicate_job(
        mongo_db,
        user_id="u1",
        url="https://de.indeed.com/viewjob?jk=9",
        title="Backend Engineer",
        company="Acme",
        location="Berlin",
    )
    assert dup and dup["source"] == "jooble"


@pytest.mark.anyio
async def test_other_users_copy_is_not_a_duplicate(mongo_db):
    await _store(mongo_db, "u1", GH, "Backend Engineer", "Acme", "Berlin", "ats")
    assert (
        await find_duplicate_job(
            mongo_db,
            user_id="u2",
            url=GH,
            title="Backend Engineer",
            company="Acme",
            location="Berlin",
        )
        is None
    )


@pytest.mark.anyio
async def test_same_title_different_company_is_not_duplicate(mongo_db):
    await _store(
        mongo_db,
        "u1",
        "https://a.com/1",
        "Backend Engineer",
        "Acme",
        "Berlin",
        "jooble",
    )
    assert (
        await find_duplicate_job(
            mongo_db,
            user_id="u1",
            url="https://b.com/2",
            title="Backend Engineer",
            company="Globex",
            location="Berlin",
        )
        is None
    )


@pytest.mark.anyio
async def test_blank_title_and_company_never_fingerprint_match(mongo_db):
    await _store(mongo_db, "u1", "https://a.com/1", "", "", "", "jooble")
    assert (
        await find_duplicate_job(
            mongo_db,
            user_id="u1",
            url="https://b.com/2",
            title="",
            company="",
        )
        is None
    )


# Boards write location and company differently for the same job.


@pytest.mark.anyio
async def test_location_format_difference_still_duplicate(mongo_db):
    await _store(
        mongo_db,
        "u1",
        "https://jooble.org/desc/1",
        "Backend Engineer",
        "Acme",
        "Berlin, Germany",
        "jooble",
    )
    assert await find_duplicate_job(
        mongo_db,
        user_id="u1",
        url="https://de.indeed.com/viewjob?jk=9",
        title="Backend Engineer",
        company="Acme",
        location="Berlin",
    )


@pytest.mark.anyio
async def test_company_suffix_difference_still_duplicate(mongo_db):
    await _store(
        mongo_db,
        "u1",
        "https://jooble.org/desc/1",
        "Backend Engineer",
        "Acme GmbH",
        "Berlin",
        "jooble",
    )
    assert await find_duplicate_job(
        mongo_db,
        user_id="u1",
        url="https://de.indeed.com/viewjob?jk=9",
        title="Backend Engineer",
        company="Acme",
        location="Berlin",
    )


@pytest.mark.anyio
async def test_job_stored_before_fingerprint_change_still_found(mongo_db):
    """Docs stored with the old exact fingerprint must still match, or every
    existing job is duplicated once after this change."""
    import hashlib

    old_fp = hashlib.sha256(b"backend engineer|acme gmbh|berlin germany").hexdigest()
    await mongo_db.jobs.insert_one(
        {
            "crawled_by": "u1",
            "url_hash": "x",
            "content_fingerprint": old_fp,
            "source": "jooble",
        }
    )
    assert await find_duplicate_job(
        mongo_db,
        user_id="u1",
        url="https://b.com/2",
        title="Backend Engineer",
        company="Acme GmbH",
        location="Berlin, Germany",
    )


@pytest.mark.parametrize(
    "company",
    ["Acme", "Acme GmbH", "ACME Inc.", "Acme Ltd", "Acme, LLC", "Acme AG", "Acme SE"],
)
def test_company_legal_suffixes_ignored(company):
    assert content_fingerprint("Dev", company, "Berlin") == content_fingerprint(
        "Dev", "Acme", "Berlin"
    )


def test_suffix_word_inside_name_is_kept():
    # only a trailing suffix is dropped: "AG Software" is not "Software"
    assert content_fingerprint("Dev", "AG Software", "") != content_fingerprint(
        "Dev", "Software", ""
    )


# ── insert: concurrent scrapers and duplicate URLs ──────────────────────────


def _doc(user_id, url, title="Backend Engineer", company="Acme", location="Berlin"):
    return {
        "crawled_by": user_id,
        "url": url,
        "url_hash": hash_url(url),
        "content_fingerprint": content_fingerprint(title, company, location),
        "title": title,
        "company": company,
        "location": location,
    }


@pytest.mark.anyio
async def test_concurrent_scrapers_store_same_job_once(mongo_db):
    """/crawl runs Jooble, Indeed and ATS with asyncio.gather: each checks then
    inserts, so without serialisation both pass the check."""
    import asyncio

    from services.job_dedup import insert_job_if_new

    results = await asyncio.gather(
        insert_job_if_new(mongo_db, _doc("u1", "https://jooble.org/desc/1")),
        insert_job_if_new(mongo_db, _doc("u1", "https://de.indeed.com/viewjob?jk=9")),
        insert_job_if_new(mongo_db, _doc("u1", GH)),
    )
    assert sorted(results) == [False, False, True]
    assert await mongo_db.jobs.count_documents({"crawled_by": "u1"}) == 1


@pytest.mark.anyio
async def test_duplicate_url_insert_returns_false_not_raises(mongo_db):
    from services.job_dedup import insert_job_if_new

    await mongo_db.jobs.create_index(
        [("crawled_by", 1), ("url_hash", 1)], unique=True, name="uniq_user_url_hash"
    )
    await mongo_db.jobs.insert_one(_doc("u1", GH, title="Old title", company="Other"))
    # A racing process (other worker) inserted the same URL between our check
    # and insert: the check misses, the unique index rejects the insert.
    real = mongo_db.jobs

    class _CheckMisses:
        async def find_one(self, *a, **k):
            return None

        def find(self, *a, **k):
            return real.find({"_id": None})

        async def insert_one(self, doc):
            return await real.insert_one(doc)

    class _Db:
        jobs = _CheckMisses()

    assert await insert_job_if_new(_Db(), _doc("u1", GH)) is False
    assert await mongo_db.jobs.count_documents({"crawled_by": "u1"}) == 1


@pytest.mark.anyio
async def test_new_job_is_inserted(mongo_db):
    from services.job_dedup import insert_job_if_new

    assert await insert_job_if_new(mongo_db, _doc("u1", GH)) is True
    assert await insert_job_if_new(mongo_db, _doc("u2", GH)) is True  # other user
