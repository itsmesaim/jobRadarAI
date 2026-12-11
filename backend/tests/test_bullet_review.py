"""Per-bullet review: each tailored bullet traced to its master CV source, risks flagged."""

import pytest

import services.apply_pack as ap
from services import bullet_review as br

STRUCT = {
    "experience": [
        {
            "company": "Fictional Labs",
            "bullets": [
                "Rebuilt invoicing service in FastAPI and PostgreSQL, cutting nightly run from 4 hours to 35 minutes",
                "Containerised services with Docker for 12 internal teams",
            ],
        },
        {
            "company": "Northwind",
            "bullets": ["Maintained Python ETL jobs feeding 3 dashboards"],
        },
    ]
}
MASTER = "Rebuilt invoicing service in FastAPI and PostgreSQL, cutting nightly run from 4 hours to 35 minutes\nContainerised services with Docker for 12 internal teams\nMaintained Python ETL jobs feeding 3 dashboards"


def _role(company, *texts, metric=True):
    return ap.TailoredRole(
        company=company,
        bullets=[ap.TailoredBullet(text=t, has_real_metric=metric) for t in texts],
    )


def _run(roles, terms=("FastAPI", "Kubernetes")):
    return br.review(roles, STRUCT, MASTER, list(terms))


def test_verbatim_reworded_and_source_found():
    out = _run(
        [
            _role(
                "Fictional Labs",
                "Containerised services with Docker for 12 internal teams",
                "Rebuilt the invoicing service in FastAPI and PostgreSQL, cutting the nightly run from 4 hours to 35 minutes",
            )
        ]
    )
    a, b = out["bullets"]
    assert a["status"] == "verbatim" and b["status"] == "reworded"
    assert b["source"].startswith("Rebuilt invoicing service") and b["flags"] == []
    assert out["summary"] == {"total": 2, "verbatim": 1, "reworded": 1, "flagged": 0}


def test_source_is_looked_up_inside_the_same_company():
    out = _run([_role("Northwind", "Maintained Python ETL jobs feeding 3 dashboards")])
    assert out["bullets"][0]["source"].startswith("Maintained Python ETL")


@pytest.mark.parametrize(
    "text,metric,flag",
    [
        (
            "Rebuilt invoicing in FastAPI, cutting the run from 4 hours to 20 minutes",
            True,
            "new number",
        ),
        (
            "Rebuilt invoicing in FastAPI and PostgreSQL using Terraform",
            True,
            "new term",
        ),
        (
            "Led a team of engineers shipping a mobile app to millions",
            True,
            "no source",
        ),
        ("Containerised services with Docker for 15 teams", False, "new number"),
    ],
)
def test_risky_bullets_are_flagged(text, metric, flag):
    out = _run([_role("Fictional Labs", text, metric=metric)])
    b = out["bullets"][0]
    assert any(flag in f for f in b["flags"]), b
    assert out["summary"]["flagged"] == 1


def test_job_terms_the_bullet_now_shows_are_listed():
    out = _run(
        [
            _role(
                "Fictional Labs",
                "Rebuilt invoicing service in FastAPI and PostgreSQL, cutting nightly run from 4 hours to 35 minutes",
            )
        ]
    )
    assert out["bullets"][0]["jd_terms"] == ["FastAPI"]


def test_stream_result_carries_bullet_review():
    import inspect

    assert "bullet_review" in inspect.getsource(ap.generate_apply_pack_stream)
