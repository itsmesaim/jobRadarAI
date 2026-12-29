"""#4: two jobs at the same company must both stay, each with its own title, dates and
bullets, in the pack, the review screen and the PDF source."""

import re
from types import SimpleNamespace

import pytest
from bson import ObjectId

from services import apply_pack as ap
from services import claim_check as cc
from services.apply_pack_backstops import humanizer_field_failures
from services.cv_latex_boilerplate import assemble_tailored_tex
from services.roles import match_roles
from tests.redteam_fake import Fake

SENIOR = [
    "Designed the Kafka event pipeline that carries every customer order.",
    "Mentored four developers through their first production releases.",
    "Moved the billing service from a single server to Kubernetes.",
]
JUNIOR = [
    "Fixed bugs in the Django admin used by the support desk.",
    "Wrote SQL reports for the finance team.",
    "Added pytest coverage to the invoice export.",
]
CV = {
    "name": "Riley Tester",
    "summary": "Python developer.",
    "skills": [
        {
            "category": "Backend",
            "items": ["Python", "Kafka", "Kubernetes", "Django", "SQL", "pytest"],
        }
    ],
    # Promoted inside one company, the company written two ways as people do.
    "experience": [
        {
            "title": "Senior Engineer",
            "company": "Acme",
            "start": "2022",
            "end": "Present",
            "bullets": SENIOR,
        },
        {
            "title": "Junior Engineer",
            "company": "acme ",
            "start": "2019",
            "end": "2022",
            "bullets": JUNIOR,
        },
    ],
}
JD = "Backend Developer. Required: Python, Kafka, SQL. You will own services. " * 8
JOB = {"_id": "j1", "title": "Backend Developer", "company": "Globex", "full_text": JD}
USER = {"cv": {"structured": CV}}


def _role(bullets, company="Acme", **extra):
    return {
        "company": company,
        "bullets": [{"text": b, "has_real_metric": False} for b in bullets],
        **extra,
    }


def _letter():
    return ap.CoverLetterParts(
        strongest_match="I built services in Python at Acme.",
        concrete_example="",
        gaps_named=[],
        close="",
    )


@pytest.fixture
def build(mongo_db, monkeypatch):
    async def run(roles):
        def reply(schema, system, human):
            if schema is ap.ApplyPackCvOnly:
                return ap.ApplyPackCvOnly(
                    tailored_summary="Python developer.",
                    tailored_experience=roles,
                    selected_projects=[],
                    selected_skills=[
                        {"category": "Backend", "items": CV["skills"][0]["items"]}
                    ],
                )
            if schema is cc.Attribution:  # cite whatever the claim was allowed to use
                return None
            return None

        monkeypatch.setattr(Fake, "reply", staticmethod(reply))

        async def pick(*a, **k):
            return SimpleNamespace(llm=Fake(), provider="openai", model="fake")

        monkeypatch.setattr(ap, "pick_llm", pick)
        previous = {
            "ats_alignment_pct": 70,
            "ats_keywords_matched": [],
            "ats_keywords_missing": [],
            "tailored_experience": [_role(SENIOR)],
            "cover_letter": _letter().model_dump(),
        }
        events = [
            e
            async for e in ap.generate_apply_pack_stream(
                JOB,
                {"_id": ObjectId(), **USER},
                {"score": 8, "gaps": []},
                part="cv",
                previous=previous,
            )
        ]
        return dict(events)["done"]

    return run


def _jobs_in_pdf(done):
    """title -> the bullet block that follows it in the LaTeX the PDF is made from."""
    content = ap.ApplyPackContent(**done["content"])
    tex, dropped = assemble_tailored_tex(USER, JOB, content)
    assert dropped == []
    out = {}
    for title in ("Senior Engineer", "Junior Engineer"):
        assert tex.count(title) == 1, f"{title} x{tex.count(title)}"
        out[title] = re.split(r"\\end\{itemize\}", tex.split(title, 1)[1])[0]
    assert tex.index("Senior Engineer") < tex.index("Junior Engineer")
    return out


def _check(done):
    jobs = _jobs_in_pdf(done)
    for title, mine, other, year in (
        ("Senior Engineer", ("Kafka", "Mentored", "Kubernetes"), "finance", "2022"),
        ("Junior Engineer", ("Django", "finance", "pytest"), "Kafka", "2019"),
    ):
        for word in mine:
            assert word in jobs[title], (title, word)
        assert other not in jobs[title] and year in jobs[title]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "roles",
    [
        [_role(SENIOR), _role(JUNIOR)],
        [_role(JUNIOR), _role(SENIOR)],  # the writer put them the other way round
        [
            _role(JUNIOR, title="Junior Engineer"),
            _role(SENIOR, title="Senior Engineer"),
        ],
        [_role(SENIOR)],  # the writer returned only one of the two
        [_role(JUNIOR)],
    ],
    ids=["in order", "reversed", "with titles", "senior only", "junior only"],
)
async def test_both_jobs_reach_the_pdf_with_their_own_content(build, roles):
    _check(await build(roles))


@pytest.mark.anyio
async def test_the_pack_text_and_review_name_both_jobs(build):
    done = await build([_role(SENIOR), _role(JUNIOR)])
    assert "Senior Engineer" in done["pack"] and "Junior Engineer" in done["pack"]
    wheres = {i["where"] for i in done["review"]["items"]}
    assert "Acme" not in wheres  # one group per job, not one per company


def test_a_split_or_extra_entry_still_finds_its_own_job():
    roles = [_role(SENIOR[:1]), _role(JUNIOR), _role(SENIOR[1:])]
    assert match_roles(roles, CV["experience"]) == [0, 1, 0]
    assert match_roles([_role(SENIOR, "Initech")], CV["experience"]) == [None]


def test_the_wording_pass_check_sees_both_jobs():
    before = {"tailored_experience": [_role(SENIOR), _role(JUNIOR)]}
    after = {
        "tailored_experience": [
            _role(SENIOR[:2] + ["Moved billing to 40 Terraform clusters."]),
            _role(JUNIOR),
        ]
    }
    fails = humanizer_field_failures(before, after, [])
    assert any("40" in f for f in fails.get("exp:Acme", [])), fails
