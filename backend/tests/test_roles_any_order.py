"""Two jobs at one company, listed by the writer the other way round: every step must still
pair each with its own CV job."""

import pytest

from services import apply_pack as ap
from services import bullet_review, claim_check, tailoring
from services.roles import match_roles
from tests.test_two_roles_one_company import CV, JUNIOR, SENIOR, _letter, _role


def _content(roles):
    return ap.ApplyPackContent(
        ats_alignment_pct=70,
        ats_keywords_matched=[],
        ats_keywords_missing=[],
        tailored_summary="",
        tailored_experience=roles,
        selected_projects=[],
        selected_skills=[],
        cover_letter=_letter(),
    )


@pytest.mark.parametrize("key", ["title", "start"])
def test_title_or_start_date_pairs_a_job_whose_bullets_were_all_rewritten(key):
    senior, junior = CV["experience"]
    roles = [
        _role(["Zzz."], **{key: junior[key]}),
        _role(["Qqq."], **{key: senior[key]}),
    ]
    assert match_roles(roles, CV["experience"]) == [1, 0]


def test_the_claim_check_gives_each_job_its_own_evidence():
    content = _content([_role(JUNIOR), _role(SENIOR)])
    own = {
        c["text"]: c["own"]
        for c in claim_check._claims(content, {"cv": {"structured": CV}})
    }
    assert own[JUNIOR[0]][0] == "E2" and own[SENIOR[0]][0] == "E1"


def test_the_bullet_review_reads_each_job_against_its_own_lines():
    roles = _content([_role(JUNIOR), _role(SENIOR)]).tailored_experience
    report = bullet_review.review(roles, CV, "\n".join(SENIOR + JUNIOR), [])
    assert report["summary"]["verbatim"] == 6, report["bullets"]
    kept, dropped = bullet_review.enforce(roles, CV)
    assert dropped == []
    assert [[b.text for b in r.bullets] for r in kept] == [JUNIOR, SENIOR]


def test_tailoring_puts_each_jobs_bullets_back_in_its_own_cv_order():
    content = _content([_role(JUNIOR[::-1]), _role(SENIOR[::-1])])
    out = tailoring._cv_order(content, CV)
    got = [[b.text for b in r.bullets] for r in out.tailored_experience]
    assert got == [JUNIOR, SENIOR]
    out = tailoring.keep_source_wording(content, CV, [])
    got = [sorted(b.text for b in r.bullets) for r in out.tailored_experience]
    assert got == [sorted(JUNIOR), sorted(SENIOR)]


def test_a_job_with_every_line_rejected_gets_its_own_cv_lines_back():
    content = _content([_role(["Invented."]), _role(SENIOR)])
    content.tailored_experience[0].title = "Junior Engineer"
    user = {"cv": {"structured": CV}}
    final = {c["slot"]: c["text"] for c in claim_check._claims(content, user)}
    final[("role", 0, 0)] = ""  # the junior job's only line
    out = claim_check._rebuild(content, user, final)
    assert [b.text for b in out.tailored_experience[0].bullets] == JUNIOR
