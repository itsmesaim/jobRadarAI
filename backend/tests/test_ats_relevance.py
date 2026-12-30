"""Company-board gate: location first, then the job TITLE must match the target role.

A job that only mentions one of the user's skills (a sales role that "sells AWS tools")
must not enter a developer's feed. With no target role at all, skills decide.
"""

import pytest

from services import ats_boards_crawler as ats
from services import jooble_crawler as jooble

DEV = {"primary_role": "Full Stack Developer", "key_skills": ["AWS", "Next.js"]}
DUBLIN = {"markets": [{"country": "Ireland", "cities": ["Dublin"], "active": True}]}
CORK = {"markets": [{"country": "Ireland", "cities": ["Cork"], "active": True}]}
REMOTE = {"markets": [{"country": "Remote", "cities": [], "active": True}]}


def test_role_full_does_not_match_full_time():
    text = "Account Executive. This is a full-time role selling to customers."
    assert not jooble._is_relevant_job(
        text, "", {"primary_role": "Full Stack Developer", "key_skills": ["Next.js"]}
    )


def test_role_phrase_still_matches():
    user = {"primary_role": "Full Stack Developer", "key_skills": ["Next.js"]}
    assert jooble._is_relevant_job("We need a Full Stack Developer", "", user)


def test_single_word_role():
    user = {"primary_role": "Developer", "key_skills": ["Rust"]}
    assert jooble._is_relevant_job("Senior Developer wanted", "", user)


def test_sales_job_with_one_matching_skill_is_rejected():
    assert not ats.title_matches_role(DEV, "Account Executive, sell AWS tools")


@pytest.mark.parametrize(
    "title",
    [
        "Fullstack Engineer",
        "Senior Full-Stack Developer",
        "Software Engineer (Full Stack)",
        "Full Stack Engineer, Payments",
    ],
)
def test_close_variants_pass(title):
    assert ats.title_matches_role(DEV, title)


@pytest.mark.parametrize(
    "title", ["Account Executive", "Sales Engineer - AWS", "Customer Success Manager"]
)
def test_other_roles_fail(title):
    assert not ats.title_matches_role(DEV, title)


@pytest.mark.parametrize(
    "title",
    [
        "Frontend Engineer",
        "Front-End Developer",
        "Backend Engineer",
        "Back End Developer",
        "Web Developer",
        "Software Developer",
        "Software Engineer",
        "Senior Next.js Engineer",
        "AWS Engineer",
    ],
)
def test_full_stack_target_accepts_neighbouring_developer_titles(title):
    assert ats.title_matches_role(DEV, title)


@pytest.mark.parametrize(
    "title",
    [
        "Sales Engineer",
        "Business Developer",
        "Developer Advocate",
        "Solutions Engineer",
        "Engineering Manager",
        "Sales Engineer - AWS",
        "Customer Support Engineer",
        "Java Developer",
    ],
)
def test_full_stack_target_still_rejects_other_jobs(title):
    assert not ats.title_matches_role(DEV, title)


@pytest.mark.parametrize(
    "title",
    [
        "Software Engineer, Customer Platform",
        "Full Stack Engineer - Marketing",
        "Frontend Developer (Partner Integrations)",
        "Backend Engineer [Sales Tools]",
    ],
)
def test_a_blocked_word_in_the_team_name_does_not_reject(title):
    assert ats.title_matches_role(DEV, title)


@pytest.mark.parametrize(
    "title",
    [
        "Sales Engineer - AWS",
        "Engineering Manager, Platform",
        "Account Executive, Developer Tools",
        "Developer Advocate (Platform)",
    ],
)
def test_a_blocked_word_in_the_job_name_still_rejects(title):
    assert not ats.title_matches_role(DEV, title)


def test_a_title_naming_one_of_your_skills_passes():
    user = {**DEV, "key_skills": ["React", "AWS"]}
    assert ats.title_matches_role(user, "React Developer")
    assert not ats.title_matches_role(
        DEV, "React Developer"
    )  # React is not in DEV's skills


def test_a_java_developer_passes_only_with_java_in_the_skills():
    assert not ats.title_matches_role(DEV, "Java Developer")
    assert ats.title_matches_role({**DEV, "key_skills": ["Java"]}, "Java Developer")
    # JavaScript is not Java
    assert not ats.title_matches_role(
        {**DEV, "key_skills": ["Java"]}, "JavaScript Developer"
    )


def test_a_skill_in_a_sales_title_still_fails():
    assert not ats.title_matches_role(DEV, "AWS Sales Engineer")
    assert not ats.title_matches_role(DEV, "AWS Developer Advocate")


def test_secondary_roles_count():
    user = {**DEV, "secondary_roles": ["Data Engineer"]}
    assert ats.title_matches_role(user, "Senior Data Engineer")


def test_no_target_role_falls_back_to_skills():
    user = {"primary_role": "", "secondary_roles": [], "key_skills": ["AWS"]}
    assert ats.title_matches_role(user, "Platform Engineer, AWS")
    assert not ats.title_matches_role(user, "Account Executive")


def test_no_role_no_skills_keeps_everything():
    assert ats.title_matches_role({}, "Anything at all")


def test_location_ok_dublin_card():
    assert ats._location_ok(DUBLIN, "Dublin, Ireland")
    assert ats._location_ok(DUBLIN, "Dublin, County Dublin, Ireland")
    assert not ats._location_ok(DUBLIN, "Sydney, Australia")


def test_location_ok_remote():
    assert not ats._location_ok(DUBLIN, "")
    assert ats._location_ok(REMOTE, "")
    # A named region needs an enabled country in it: the Remote card is not enough.
    assert not ats._location_ok(REMOTE, "Remote - Europe")


def test_no_location_preference_keeps_everything():
    assert ats._location_ok({}, "Sydney, Australia")


def test_location_ok_cork_matches_cork_card():
    assert ats._location_ok(CORK, "Cork, Ireland")
    assert ats._location_ok(CORK, "Cork")


@pytest.mark.parametrize(
    "where", ["Dublin, Ohio", "Dublin, OH, United States", "Dublin, CA", "Dublin, USA"]
)
def test_dublin_ohio_is_not_dublin_ireland(where):
    assert not ats._location_ok(DUBLIN, where)


@pytest.mark.parametrize("where", ["Dublin, Ireland", "Dublin, IE", "Dublin"])
def test_real_dublin_passes(where):
    assert ats._location_ok(DUBLIN, where)


def test_us_dublin_passes_for_a_us_card():
    us = {
        "markets": [{"country": "United States", "cities": ["Dublin"], "active": True}]
    }
    assert ats._location_ok(us, "Dublin, Ohio")


def test_no_role_user_still_gets_location_check():
    user = {**DUBLIN, "primary_role": "", "key_skills": ["AWS"]}
    assert ats.board_job_ok(user, "Platform Engineer, AWS", "Dublin, Ireland")
    assert not ats.board_job_ok(user, "Platform Engineer, AWS", "Sydney, Australia")
    assert not ats.board_job_ok(user, "Account Executive", "Dublin, Ireland")


@pytest.mark.anyio
async def test_crawl_keeps_only_the_right_role_in_the_right_place(
    mongo_db, monkeypatch
):
    from tests.test_crawlers import _listing

    res = await mongo_db.users.insert_one(
        {**DEV, **DUBLIN, "email": "t@example.com", "ats_boards": ["greenhouse:acme"]}
    )
    text = "We build AWS and Next.js services for customers. " * 4
    rows = [
        _listing("Full Stack Developer", "https://x.test/1", text=text),
        _listing("Full Stack Developer", "https://x.test/2", text=text),
        _listing("Account Executive, sell AWS tools", "https://x.test/3", text=text),
    ]
    rows[0]["location"] = "Dublin, Ireland"
    rows[1]["location"] = "Sydney, Australia"
    rows[2]["location"] = "Dublin, Ireland"

    async def fake(client, slug):
        return rows

    monkeypatch.setitem(ats._FETCHERS, "greenhouse", fake)
    out = await ats.crawl_jobs_for_user_ats_boards({"_id": res.inserted_id})
    assert out["stored"] == 1
    kept = await mongo_db.jobs.find_one({"crawled_by": str(res.inserted_id)})
    assert kept["url"] == "https://x.test/1"


# AUDIT #9: "City, ST" is the usual US board format and was dropped.
@pytest.mark.parametrize(
    "where",
    [
        "Chicago, IL", "Boston, MA", "Mountain View, California", "Denver, CO",
        "Atlanta, Georgia", "Washington, DC",
    ],
)  # fmt: skip
def test_location_ok_us_city_and_state(where):
    assert ats._location_ok({"markets": [{"country": "United States"}]}, where)


@pytest.mark.parametrize(
    "where", ["Toronto, CA", "Berlin, DE", "Tbilisi, Georgia", "Pune, IN", "Sydney"]
)
def test_location_ok_us_card_refuses_other_places(where):
    assert not ats._location_ok({"markets": [{"country": "United States"}]}, where)
