"""Jooble call limits and the built-in company boards. No network: httpx gets a MockTransport,
and board fetchers are replaced by fakes that count their calls."""

import json

import httpx
import pytest

from config import settings
from services import ats_boards_crawler as ats
from services import source_errors as se

JD = "We build Python and TypeScript services for payments customers every day. " * 4


# (Jooble caps and the all-locations rule: tests/test_search_all_locations.py)


def _card(country, **over):
    return {
        "country": country, "cities": [], "active": True, "sponsorship": "not_needed",
        "visa_type": "", "salary_amount": None, "salary_currency": "", "salary_period": "",
        **over,
    }  # fmt: skip


async def _user(db, country="Ireland", **over):
    doc = {
        "email": "t@example.com", "primary_role": "Software Engineer",
        "experience_level": "mid", "key_skills": ["Python", "TypeScript"],
        "markets": [_card(country)], **over,
    }  # fmt: skip
    res = await db.users.insert_one(doc)
    return await db.users.find_one({"_id": res.inserted_id})


# ── Built-in boards ─────────────────────────────────────────────────────────────


def _posting(title, location, n):
    return {
        "title": title, "url": f"https://example.com/{n}", "company": f"Co{n}",
        "location": location, "full_text": JD, "snippet": JD[:200],
        "posted_at": None, "source": "greenhouse", "query": "greenhouse:acme",
    }  # fmt: skip


class Boards:
    """Fake board APIs. `calls` counts real fetches per board; `fail` names broken boards."""

    def __init__(self, monkeypatch, tmp_path, data, builtin, fail=()):
        self.calls: dict[str, int] = {}
        self.fail = set(fail)
        path = tmp_path / "global_boards.json"
        path.write_text(json.dumps([{"board": b} for b in builtin]))
        monkeypatch.setattr(ats, "GLOBAL_BOARDS_FILE", path)
        monkeypatch.setattr(settings, "global_boards_enabled", True)

        def make(kind):
            async def fetch(client, slug):
                key = f"{kind}:{slug}"
                self.calls[key] = self.calls.get(key, 0) + 1
                if key in self.fail:
                    raise httpx.ConnectError("down")
                return [{**j, "query": key} for j in data.get(key, [])]

            return fetch

        monkeypatch.setattr(
            ats, "_FETCHERS", {k: make(k) for k in ("greenhouse", "lever", "ashby")}
        )


DATA = {
    "greenhouse:acme": [
        _posting("Software Engineer", "Dublin, Ireland", 1),
        _posting("Software Engineer", "Bangalore, India", 2),
        _posting("Software Engineer", "San Francisco, CA, United States", 3),
        _posting("Sales Engineer", "Dublin, Ireland", 4),  # a sales job, never shown
    ],
    "lever:globex": [_posting("Software Engineer", "Dublin, Ireland", 5)],
}
BUILTIN = ["greenhouse:acme", "lever:globex"]


async def _stored(db, user):
    return [j async for j in db.jobs.find({"crawled_by": str(user["_id"])})]


@pytest.mark.anyio
async def test_each_user_gets_only_jobs_in_their_own_country(
    mongo_db, monkeypatch, tmp_path
):
    Boards(monkeypatch, tmp_path, DATA, BUILTIN)
    ie = await _user(mongo_db, "Ireland")
    india = await _user(mongo_db, "India")
    us = await _user(mongo_db, "United States")
    for u in (ie, india, us):
        await ats.crawl_jobs_for_user_ats_boards(u)
    where = {n: sorted(j["location"] for j in await _stored(mongo_db, u))
             for n, u in (("ie", ie), ("in", india), ("us", us))}  # fmt: skip
    assert where["ie"] == ["Dublin, Ireland", "Dublin, Ireland"]
    assert where["in"] == ["Bangalore, India"]
    assert where["us"] == ["San Francisco, CA, United States"]
    titles = {j["title"] for u in (ie, india, us) for j in await _stored(mongo_db, u)}
    assert "Sales Engineer" not in titles


@pytest.mark.anyio
async def test_a_board_is_fetched_once_for_every_user(mongo_db, monkeypatch, tmp_path):
    boards = Boards(monkeypatch, tmp_path, DATA, BUILTIN)
    for country in ("Ireland", "India", "United States"):
        await ats.crawl_jobs_for_user_ats_boards(await _user(mongo_db, country))
    assert boards.calls == {"greenhouse:acme": 1, "lever:globex": 1}


@pytest.mark.anyio
async def test_a_user_with_no_boards_of_their_own_still_gets_the_builtin_ones(
    mongo_db, monkeypatch, tmp_path
):
    Boards(monkeypatch, tmp_path, DATA, BUILTIN)
    user = await _user(mongo_db, "Ireland")
    assert not user.get("ats_boards")
    res = await ats.crawl_jobs_for_user_ats_boards(user)
    assert res["boards"] == 2 and res["own_boards"] == 0 and res["stored"] == 2


def test_own_boards_come_first_and_are_not_repeated(monkeypatch, tmp_path):
    Boards(monkeypatch, tmp_path, DATA, BUILTIN + ["ashby:other"])
    got = ats.boards_for_user({"ats_boards": ["ashby:mine", "greenhouse:acme"]})
    assert got[:2] == [("ashby", "mine"), ("greenhouse", "acme")]
    assert sorted(got[2:]) == [("ashby", "other"), ("lever", "globex")]


def test_the_builtin_list_can_be_switched_off(monkeypatch, tmp_path):
    Boards(monkeypatch, tmp_path, DATA, BUILTIN)
    monkeypatch.setattr(settings, "global_boards_enabled", False)
    assert ats.boards_for_user({}) == []
    assert ats.boards_for_user({"ats_boards": ["lever:mine"]}) == [("lever", "mine")]


def test_a_missing_data_file_means_no_builtin_boards(monkeypatch, tmp_path):
    monkeypatch.setattr(ats, "GLOBAL_BOARDS_FILE", tmp_path / "nope.json")
    assert ats.global_boards() == []


@pytest.mark.anyio
async def test_one_broken_board_never_fails_the_search_or_shows_an_error(
    mongo_db, monkeypatch, tmp_path
):
    Boards(monkeypatch, tmp_path, DATA, BUILTIN, fail={"greenhouse:acme"})
    user = await _user(mongo_db, "Ireland")
    res = await ats.crawl_jobs_for_user_ats_boards(user)
    assert res["stored"] == 1  # the other board still delivered
    assert res["errors"] == []  # a company page being down is not the user's problem
    summary = se.summarize(
        jooble={"found": 0, "stored": 0, "errors": []},
        indeed={"found": 0, "stored": 0, "errors": []},
        ats=res,
    )
    assert not summary["all_failed"] and summary["message"] is None


@pytest.mark.anyio
async def test_the_users_own_broken_board_is_reported(mongo_db, monkeypatch, tmp_path):
    Boards(monkeypatch, tmp_path, DATA, BUILTIN, fail={"lever:mine"})
    user = await _user(mongo_db, "Ireland", ats_boards=["lever:mine"])
    res = await ats.crawl_jobs_for_user_ats_boards(user)
    assert res["errors"] == [{"source": "ats", "kind": "network"}]
    assert res["stored"] == 2  # built-in boards still worked


@pytest.mark.anyio
async def test_all_builtin_boards_down_is_one_network_error(
    mongo_db, monkeypatch, tmp_path
):
    Boards(monkeypatch, tmp_path, DATA, BUILTIN, fail=set(BUILTIN))
    res = await ats.crawl_jobs_for_user_ats_boards(await _user(mongo_db, "Ireland"))
    assert res["stored"] == 0
    assert res["errors"] == [{"source": "ats", "kind": "network"}]


@pytest.mark.anyio
async def test_one_search_cannot_flood_an_account(mongo_db, monkeypatch, tmp_path):
    many = {
        f"greenhouse:b{i}": [_posting("Software Engineer", "Dublin, Ireland", i * 100 + k)
                             for k in range(20)] for i in range(5)
    }  # fmt: skip
    Boards(monkeypatch, tmp_path, many, list(many))
    monkeypatch.setattr(settings, "global_board_max_per_run", 3)
    monkeypatch.setattr(settings, "ats_max_stored_per_run", 10)
    user = await _user(mongo_db, "Ireland")
    res = await ats.crawl_jobs_for_user_ats_boards(user)
    assert res["stored"] == 10  # the per-search cap
    per_company = {}
    for j in await _stored(mongo_db, user):
        per_company[j["query"]] = per_company.get(j["query"], 0) + 1
    assert max(per_company.values()) <= 3  # one company cannot take it all


@pytest.mark.anyio
async def test_the_schedulers_smaller_cap_is_kept(mongo_db, monkeypatch, tmp_path):
    many = {
        "greenhouse:a": [
            _posting("Software Engineer", "Dublin, Ireland", k) for k in range(9)
        ]
    }
    Boards(monkeypatch, tmp_path, many, ["greenhouse:a"])
    monkeypatch.setattr(settings, "global_board_max_per_run", 9)
    res = await ats.crawl_jobs_for_user_ats_boards(
        await _user(mongo_db, "Ireland"), max_stored=4
    )
    assert res["stored"] == 4


def test_the_shipped_list_is_real_data():
    path = ats.GLOBAL_BOARDS_FILE
    entries = json.loads(path.read_text())
    boards = [ats.parse_ats_board(e["board"]) for e in entries]
    assert all(boards) and len(set(boards)) == len(boards)
    assert 40 <= len(entries) <= 60
