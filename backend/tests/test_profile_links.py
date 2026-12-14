"""The user can correct or remove the links a CV gave. Only their edits are stored."""

import pytest

from services.cv_latex_boilerplate import _header_links_line
from tests.test_abuse_limits import api  # noqa: F401  (fixture)

CV = {"structured": {"links": {"linkedin": "linkedin.com/in/from-cv", "github": None}}}


@pytest.mark.anyio
async def test_links_start_from_the_cv(api):  # noqa: F811
    c, db, uid, _ = api
    await db.users.update_one({"_id": uid}, {"$set": {"cv": CV}})
    got = (await c.get("/users/preferences")).json()
    assert got["link_linkedin"] == "https://linkedin.com/in/from-cv"
    assert got["link_github"] == "" and got["link_website"] == ""


@pytest.mark.anyio
async def test_edits_win_removals_stay_and_untouched_links_follow_the_cv(
    api,  # noqa: F811
):
    c, db, uid, _ = api
    await db.users.update_one({"_id": uid}, {"$set": {"cv": CV}})
    sent = {
        "link_linkedin": "",  # removed
        "link_github": "github.com/me",  # added
        "link_website": "",  # untouched: the CV has none
    }
    assert (await c.patch("/users/preferences", json=sent)).status_code == 200
    user = await db.users.find_one({"_id": uid})
    assert user["links"] == {"linkedin": "", "github": "https://github.com/me"}
    header = _header_links_line(user)
    assert "from-cv" not in header and "github.com/me" in header

    # A new upload brings a website: it shows, and the edits are kept.
    newer = {"links": {"linkedin": "linkedin.com/in/new", "website": "me.dev"}}
    await db.users.update_one({"_id": uid}, {"$set": {"cv.structured": newer}})
    got = (await c.get("/users/preferences")).json()
    assert (got["link_linkedin"], got["link_website"]) == ("", "https://me.dev")


@pytest.mark.anyio
async def test_saving_the_cv_value_back_stores_nothing(api):  # noqa: F811
    c, db, uid, _ = api
    await db.users.update_one(
        {"_id": uid}, {"$set": {"cv": CV, "links": {"linkedin": ""}}}
    )
    sent = {"link_linkedin": "https://linkedin.com/in/from-cv"}
    assert (await c.patch("/users/preferences", json=sent)).status_code == 200
    assert not (await db.users.find_one({"_id": uid})).get("links")


@pytest.mark.anyio
async def test_an_old_tab_leaves_links_alone_and_bad_addresses_are_refused(
    api,  # noqa: F811
):
    c, db, uid, _ = api
    await db.users.update_one({"_id": uid}, {"$set": {"links": {"github": ""}}})
    assert (await c.patch("/users/preferences", json={})).status_code == 200
    assert (await db.users.find_one({"_id": uid}))["links"] == {"github": ""}
    for bad in ("javascript:alert(1)", "not a link", "linkedin"):
        r = await c.patch("/users/preferences", json={"link_linkedin": bad})
        assert r.status_code == 422, bad


@pytest.mark.anyio
async def test_a_bare_word_from_the_parser_never_blocks_saving(api):  # noqa: F811
    c, db, uid, _ = api
    words = {"structured": {"links": {"linkedin": "LinkedIn", "github": "N/A"}}}
    await db.users.update_one({"_id": uid}, {"$set": {"cv": words}})
    got = (await c.get("/users/preferences")).json()
    assert got["link_linkedin"] == "" and got["link_github"] == ""
    sent = {k: got[k] for k in ("link_linkedin", "link_github", "link_website")}
    assert (await c.patch("/users/preferences", json=sent)).status_code == 200
