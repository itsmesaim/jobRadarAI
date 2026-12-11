"""Regression set for apply pack quality. No model: a known-good pack must pass,
and each one-fault mutation of it must be caught by services.pack_quality."""

import copy

import pytest

from services.pack_quality import check_pack
from tests.fixtures.pack_cases import CASES


def _check(case, content=None):
    return check_pack(
        content or case["content"],
        master_text=case["master"],
        structured=case["structured"],
    )


@pytest.fixture(params=CASES, ids=lambda f: f.__name__)
def case(request):
    return request.param()


def test_good_pack_passes(case):
    assert _check(case) == []


def _mut(case, fn):
    c = copy.deepcopy(case["content"])
    fn(c)
    return _check(case, c)


def _strip_keywords(c):
    """Same length and shape, but none of the job's terms appear anywhere."""
    c.selected_skills = []
    c.tailored_summary = "Developer with relevant experience."
    for r in c.tailored_experience:
        for b in r.bullets:
            b.text, b.has_real_metric = "Did useful work for the team", True
    pad = (
        "I enjoy solving practical problems and learning from the people around me. "
        * 4
    )
    c.cover_letter.strongest_match = pad
    c.cover_letter.concrete_example = pad
    c.cover_letter.close = pad


MUTATIONS = {
    "invented number": (
        lambda c: setattr(
            c.tailored_experience[0].bullets[0],
            "text",
            "Cut the nightly run from 4 hours to 35 minutes and saved 2 million dollars",
        ),
        "invented",
    ),
    "unflagged number": (
        lambda c: (
            setattr(
                c.tailored_experience[-1].bullets[0],
                "text",
                c.tailored_experience[-1].bullets[0].text + " for 9 dashboards",
            )
            or setattr(c.tailored_experience[-1].bullets[0], "has_real_metric", False)
        ),
        "number",
    ),
    "invented tool": (
        lambda c: setattr(
            c.tailored_experience[1].bullets[1],
            "text",
            "Raised pytest coverage to 80% using Terraform and Snowflake",
        ),
        "invented",
    ),
    "fake skill": (
        lambda c: c.selected_skills[0].items.append("Kubernetes"),
        "skill not in master",
    ),
    "employer dropped": (lambda c: c.tailored_experience.pop(), "employer dropped"),
    "em dash": (
        lambda c: setattr(
            c, "tailored_summary", c.tailored_summary + " — always learning"
        ),
        "dash",
    ),
    "cliche letter": (
        lambda c: setattr(
            c.cover_letter,
            "strongest_match",
            "I am writing to apply. I am passionate about backend work and a team player.",
        ),
        "cliche",
    ),
    "hidden gap": (lambda c: setattr(c.cover_letter, "gaps_named", []), "real gap"),
    "letter too short": (
        lambda c: (
            setattr(c.cover_letter, "concrete_example", "I built things."),
            setattr(c.cover_letter, "gaps_named", ["No Kubernetes."]),
        ),
        "letter length",
    ),
    "summary too long": (
        lambda c: setattr(c, "tailored_summary", "word " * 70),
        "summary too long",
    ),
    "duplicate bullets": (
        lambda c: c.tailored_experience[0].bullets.append(
            copy.deepcopy(c.tailored_experience[0].bullets[0])
        ),
        "duplicate",
    ),
    "coverage drop": (_strip_keywords, "missed but in master"),
}


@pytest.mark.parametrize("name", MUTATIONS)
def test_fault_is_caught(case, name):
    fn, needle = MUTATIONS[name]
    fails = _mut(case, fn)
    assert any(needle in f for f in fails), (name, fails)


def test_flattering_hook_is_caught(case):
    c = copy.deepcopy(case["content"])
    c.cover_letter.why_this_job = (
        "Your award-winning culture and recent funding inspire me deeply."
    )
    fails = check_pack(
        c,
        master_text=case["master"],
        structured=case["structured"],
        jd_text="FastAPI PostgreSQL invoicing React JavaScript",
    )
    assert any("not from the posting" in f for f in fails)
