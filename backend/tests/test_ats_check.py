"""A company careers link is checked when added, instead of silently finding nothing."""

import pytest

from services import ats_boards_crawler as ats
from tests.test_abuse_limits import api  # noqa: F401  (fixture)


@pytest.fixture
def boards(monkeypatch):
    fetched = []

    async def greenhouse(client, slug):
        fetched.append(slug)
        return [{}, {}] if slug == "stripe" else []

    monkeypatch.setitem(ats._FETCHERS, "greenhouse", greenhouse)
    return fetched


async def _check(c, entry):
    r = await c.post("/users/ats-boards/check", json={"entry": entry})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.anyio
async def test_bad_link_says_why_and_fetches_nothing(api, boards):  # noqa: F811
    c, *_ = api
    for entry in ("https://example.com/careers", "greenhouse:a/b?x=1"):
        got = await _check(c, entry)
        assert got["ok"] is False and "Greenhouse, Lever or Ashby" in got["message"]
    assert boards == []


@pytest.mark.anyio
async def test_good_board_reports_opening_count(api, boards):  # noqa: F811
    got = await _check(api[0], "https://boards.greenhouse.io/stripe")
    assert got["ok"] is True and got["openings"] == 2
