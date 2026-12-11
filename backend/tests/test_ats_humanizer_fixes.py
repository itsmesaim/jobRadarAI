"""ATS + humanizer fixes: per-field revert, JD-only terms, text-based matching,
revise trigger, KEEP_TERMS, cover-retry integrity, prompt alignment, notes."""

import pathlib

import pytest

import services.apply_pack as ap
from services import keyword_coverage as kc
from services.apply_pack_backstops import split_ats_issues, validate_notes
from services.apply_pack_graph import _HumanizerPass, stream_apply_pack_graph
from tests.conftest import FakeStructuredLLM

USAGE = {"user_id": None, "provider": "fake", "model": "fake"}
JD = "Backend Engineer. We use Python, FastAPI, Docker and Kubernetes."
MASTER = "Fictional Labs FastAPI 2M requests Docker Northwind Python ETL 3 dashboards"


def _role(company, *texts):
    return ap.TailoredRole(
        company=company,
        bullets=[ap.TailoredBullet(text=t, has_real_metric=False) for t in texts],
    )


def _letter(**kw):
    base = dict(
        strongest_match="I build FastAPI services.",
        concrete_example="At Fictional Labs I built FastAPI services handling 2M requests per day.",
        gaps_named=["I have not used Kubernetes in production yet."],
        close="I would like to help scale your API platform.",
    )
    return ap.CoverLetterParts(**{**base, **kw})


def _draft(**kw):
    base = dict(
        tailored_summary="Backend developer shipping FastAPI services in Python.",
        tailored_experience=[
            _role(
                "Fictional Labs", "Built FastAPI services handling 2M requests per day"
            ),
            _role("Northwind", "Maintained Python ETL jobs feeding 3 dashboards"),
        ],
        cover_letter=_letter(),
        selected_projects=[],
        selected_skills=[],
    )
    return ap.ApplyPackDraft(**{**base, **kw})


def _critique(matched, missing, *issues):
    return ap.ATSCritique(
        ats_alignment_pct=70,
        ats_keywords_matched=matched,
        ats_keywords_missing=missing,
        issues=list(issues),
    )


def _pass(d, **kw):
    return _HumanizerPass(
        tailored_summary=kw.get("summary", d.tailored_summary),
        tailored_experience=kw.get("experience", d.tailored_experience),
        cover_letter=kw.get("cover", d.cover_letter),
        still_ai_notes=kw.get("notes", []),
    )


async def _run(llm, jd=JD, master=MASTER):
    stages, final = [], None
    async for kind, data in stream_apply_pack_graph(
        job_header="ROLE: Backend Engineer",
        jd_block=f"JD:\n{jd}",
        jd_text=jd,
        master_cv=master,
        cv_context="{}",
        llm=llm,
        kwargs={},
        usage_kwargs=USAGE,
    ):
        if kind == "stage":
            stages.append(data["stage"])
        else:
            final = data
    return stages, final


# 1. humanizer reverts per field --------------------------------------------
@pytest.mark.anyio
async def test_failed_company_reverts_only_that_company():
    d = _draft()
    better = [
        _role(
            "Fictional Labs", "Built FastAPI services that handle 2M requests per day"
        ),
        _role(
            "Northwind", "Maintained Python ETL jobs feeding 9 dashboards"
        ),  # new number
    ]
    llm = FakeStructuredLLM(
        [
            d,
            _critique(["FastAPI", "Python"], ["Kubernetes"]),
            _pass(d, summary="I ship FastAPI in Python.", experience=better),
        ]
    )
    _, f = await _run(llm)
    assert f["humanizer_reverted_fields"] == ["exp:Northwind"]
    assert f["humanizer_fallback"] == ""
    assert f["final_summary"] == "I ship FastAPI in Python."
    assert "that handle" in f["final_experience"][0]["bullets"][0]["text"]
    assert "3 dashboards" in f["final_experience"][1]["bullets"][0]["text"]


@pytest.mark.anyio
async def test_failed_cover_reverts_only_the_cover():
    d = _draft()
    bad = _letter(
        concrete_example="At Fictional Labs I built FastAPI services handling 7M requests per day."
    )
    llm = FakeStructuredLLM(
        [
            d,
            _critique(["FastAPI"], ["Kubernetes"]),
            _pass(d, summary="I ship FastAPI in Python.", cover=bad),
        ]
    )
    _, f = await _run(llm)
    assert f["humanizer_reverted_fields"] == ["cover"]
    assert (
        f["final_cover_letter"]["concrete_example"] == d.cover_letter.concrete_example
    )
    assert f["final_summary"] == "I ship FastAPI in Python."


@pytest.mark.anyio
async def test_every_field_failing_is_a_full_fallback():
    d = _draft()
    bad = _letter(concrete_example="I built FastAPI at 7M requests per day.")
    llm = FakeStructuredLLM(
        [
            d,
            _critique(["FastAPI"], []),
            _pass(
                d,
                summary="FastAPI with 8 years.",
                experience=[
                    _role("Fictional Labs", "Built FastAPI at 9M"),
                    _role("Northwind", "Python 5 dashboards"),
                ],
                cover=bad,
            ),
        ]
    )
    _, f = await _run(llm)
    assert f["humanizer_fallback"] == "integrity"
    assert f["final_summary"] == d.tailored_summary


# 2. term lists: JD text only ------------------------------------------------
def test_only_in_jd_drops_terms_from_the_cv():
    got = kc.only_in_jd(["FastAPI", "pytest", "docker", "Kube"], JD)
    assert got == [
        "FastAPI",
        "docker",
    ]  # case-insensitive, whole word, no "Kube" in "Kubernetes"


@pytest.mark.anyio
async def test_terms_not_in_jd_never_reach_the_result():
    d = _draft()
    llm = FakeStructuredLLM(
        [d, _critique(["FastAPI", "pytest"], ["Terraform", "Kubernetes"]), _pass(d)]
    )
    _, f = await _run(llm)
    seen = f["ats_keywords_matched"] + f["ats_keywords_missing"]
    assert "pytest" not in seen and "Terraform" not in seen


# matched = in the draft text; master-only goes to revise ---------------------
@pytest.mark.anyio
async def test_term_only_in_master_is_missing_and_triggers_one_revise():
    d = _draft()
    revision = ap.ApplyPackRevision(
        **_draft(
            tailored_experience=[
                _role(
                    "Fictional Labs",
                    "Built FastAPI services in Docker handling 2M requests per day",
                ),
                _role("Northwind", "Maintained Python ETL jobs feeding 3 dashboards"),
            ]
        ).model_dump(),
        ats_fixes=["Added Docker."],
    )
    llm = FakeStructuredLLM(
        [d, _critique(["FastAPI", "Docker"], ["Kubernetes"]), revision, _pass(revision)]
    )
    stages, f = await _run(llm)
    assert stages.count("revising") == 1  # one extra pass at most
    prompt = llm.prompt_text(2)
    assert (
        "'Docker' is in MASTER CV" in prompt
        and "Do not add it to the cover letter" in prompt
    )
    # the lists come from the text that ships, so Docker is matched only after the revise
    assert (
        "Docker" in f["ats_keywords_matched"]
        and "Docker" not in f["ats_keywords_missing"]
    )
    assert f["ats_keywords_missing"] == ["Kubernetes"]


@pytest.mark.anyio
async def test_nothing_missed_means_no_revise():
    d = _draft()
    llm = FakeStructuredLLM([d, _critique(["FastAPI"], ["Kubernetes"]), _pass(d)])
    stages, _ = await _run(llm)
    assert "revising" not in stages


# 3. final numbers come from the final text -----------------------------------
@pytest.mark.anyio
async def test_keyword_lists_follow_the_final_text_not_the_ats_pass():
    d = _draft()
    # humanizer reverts the summary (new number) but keeps the bullets: lists still match the text
    llm = FakeStructuredLLM(
        [
            d,
            _critique(["FastAPI", "Python"], ["Kubernetes"]),
            _pass(d, summary="FastAPI and Python for 12 years."),
        ]
    )
    _, f = await _run(llm)
    assert f["final_summary"] == d.tailored_summary
    assert f["ats_keywords_matched"] == ["FastAPI", "Python"]


# 5. KEEP_TERMS sent and enforced ---------------------------------------------
@pytest.mark.anyio
async def test_keep_terms_are_sent_and_a_lost_term_reverts_the_field():
    d = _draft()
    llm = FakeStructuredLLM(
        [
            d,
            _critique(["FastAPI", "Python"], []),
            _pass(d, summary="I ship backend services."),
        ]
    )
    _, f = await _run(llm)
    sent = llm.prompt_text(2)
    assert "KEEP_TERMS" in sent and "- FastAPI" in sent and "- Python" in sent
    assert f["humanizer_reverted_fields"] == ["summary"]
    assert f["final_summary"] == d.tailored_summary


# 6. banned-phrase retry goes through the integrity check ----------------------
@pytest.mark.anyio
async def test_cover_retry_with_a_new_number_is_not_shipped():
    cover = _letter(close="I look forward to hearing from you.")
    bad = _letter(close="I would like to help scale the API to 50M requests.")
    llm = FakeStructuredLLM([bad])
    got = await ap._retry_banned_cover(
        cover,
        llm=llm,
        kwargs={},
        usage_kwargs=USAGE,
        context="x",
        summary="Backend developer.",
        experience=[
            _role(
                "Fictional Labs", "Built FastAPI services handling 2M requests per day"
            )
        ],
    )
    assert got is cover


@pytest.mark.anyio
async def test_clean_cover_retry_is_shipped():
    cover = _letter(close="I look forward to hearing from you.")
    good = _letter(close="I would like to help scale your platform.")
    got = await ap._retry_banned_cover(
        cover,
        llm=FakeStructuredLLM([good]),
        kwargs={},
        usage_kwargs=USAGE,
        context="x",
        summary="Backend developer.",
        experience=[
            _role(
                "Fictional Labs", "Built FastAPI services handling 2M requests per day"
            )
        ],
    )
    assert got is good


# rules in the prompts ---------------------------------------------------------
def test_unsupported_claim_is_owned_by_the_drafter():
    issue = ap.ATSIssue(
        tier="R2", owner="humanizer", reason="Claim 'led a team' is not in MASTER CV"
    )
    revise, hum, _ = split_ats_issues([issue])
    assert revise and not hum


def test_prompts_state_the_matching_rules():
    assert "actual DRAFT text" in ap.ATS_CRITIQUE_SYSTEM_PROMPT
    assert "terms that appear in the JD text itself" in ap.ATS_CRITIQUE_SYSTEM_PROMPT
    assert "never matched" in ap.ATS_CRITIQUE_SYSTEM_PROMPT
    assert "Do not add JD keywords to the cover letter" in ap.ATS_REVISION_SYSTEM_PROMPT
    assert "cover-letter, project" not in ap.ATS_REVISION_SYSTEM_PROMPT


# 7. skill files match what the app sends --------------------------------------
def test_skill_files_only_name_inputs_the_app_sends():
    skills = pathlib.Path(__file__).resolve().parent.parent / "skills"
    ats = (skills / "ats_critic_prompt.md").read_text()
    hum = (skills / "humanizer_prompt.md").read_text()
    for text in (ats, hum):
        for gone in (
            "BACKSTOP_REPORT",
            "apply_patches",
            "questions_for_user",
            "HumanizerOutput",
            "DRAFT_CV",
        ):
            assert gone not in text
    assert "KEEP_TERMS" in hum and "MASTER_CV" in hum and "BRIEF" in hum
    assert "owner `drafter`" in ats


# 8. notes ------------------------------------------------------------------------
def test_notes_not_backed_by_cv_or_jd_are_dropped():
    src = MASTER + "\n" + JD
    kept, dropped = validate_notes(
        [
            "Roles here are dating from 2019 or earlier.",
            "The JD wants Kubernetes and the CV has none.",
            "Needs your input: Years of Go?",
            "Posting asks for 9 years of Python.",
        ],
        src,
    )
    assert dropped == [
        "Roles here are dating from 2019 or earlier.",
        "Posting asks for 9 years of Python.",
    ]
    assert kept[0].startswith("The JD wants Kubernetes") and kept[1].startswith(
        "Needs your input"
    )


@pytest.mark.anyio
async def test_humanizer_notes_are_not_shown_to_the_user():
    d = _draft()
    llm = FakeStructuredLLM(
        [
            d,
            _critique(["FastAPI"], []),
            _pass(d, notes=["bullet 2 still sounds generic"]),
        ]
    )
    _, f = await _run(llm)
    assert not any("generic" in n for n in f["final_notes"])


def test_pronoun_i_mid_sentence_is_not_a_new_term():
    from services.apply_pack_backstops import new_facts

    assert (
        new_facts("Built FastAPI services.", "Built FastAPI services, and I ran them.")
        == []
    )


# 3. the revise pass must not delete the only evidence of a JD term ---------------
def test_skill_that_evidences_a_jd_term_is_restored():
    kept = [ap.SelectedSkillGroup(category="Backend", items=["Python"])]
    master = [
        {"category": "Backend", "items": ["Python"]},
        {"category": "Tools", "items": ["Docker", "GitHub Actions"]},
    ]
    got = ap._restore_skills_for_terms(
        kept, ["CI/CD", "Python"], master, "Built Python services"
    )
    assert [(g.category, g.items) for g in got] == [
        ("Backend", ["Python"]),
        ("Tools", ["GitHub Actions"]),
    ]
    # nothing to do once the CV text already has the term
    assert (
        ap._restore_skills_for_terms(kept, ["CI/CD"], master, "CI/CD pipelines") is kept
    )


def test_revise_prompt_forbids_deleting_skills():
    assert "Never delete a real skill" in ap.ATS_REVISION_SYSTEM_PROMPT
    ats = (
        pathlib.Path(__file__).resolve().parent.parent
        / "skills"
        / "ats_critic_prompt.md"
    ).read_text()
    assert "only evidence of a JD keyword" in ats


# 1 + 2. letter exempt from KEEP_TERMS, project bullets humanized per project ------
@pytest.mark.anyio
async def test_letter_may_drop_a_keep_term():
    d = _draft()
    cover = _letter(
        strongest_match="I build backend services."
    )  # drops FastAPI from the letter
    llm = FakeStructuredLLM([d, _critique(["FastAPI"], []), _pass(d, cover=cover)])
    _, f = await _run(llm)
    assert f["humanizer_reverted_fields"] == []
    assert f["final_cover_letter"]["strongest_match"] == "I build backend services."


def _with_projects():
    return _draft(
        selected_projects=[
            ap.SelectedProject(
                name="Alpha",
                bullets=["Built Alpha with FastAPI for 3 teams", "Wrote Alpha tests"],
            ),
            ap.SelectedProject(
                name="Beta", bullets=["Built Beta in Python", "Shipped Beta weekly"]
            ),
        ]
    )


@pytest.mark.anyio
async def test_project_bullets_are_humanized_and_reverted_per_project():
    d = _with_projects()
    after = [
        ap.SelectedProject(
            name="Alpha",
            bullets=["Built Alpha with FastAPI for 3 teams", "Tested Alpha"],
        ),
        ap.SelectedProject(
            name="Beta",
            bullets=["Built Beta in Python for 40 users", "Shipped Beta weekly"],
        ),  # new number
    ]
    h = _pass(d)
    h.selected_projects = after
    _, f = await _run(FakeStructuredLLM([d, _critique(["FastAPI"], []), h]))
    assert f["humanizer_reverted_fields"] == ["proj:Beta"]
    by = {p["name"]: p["bullets"] for p in f["final_projects"]}
    assert by["Alpha"][1] == "Tested Alpha" and by["Beta"][0] == "Built Beta in Python"


@pytest.mark.anyio
async def test_project_losing_a_keep_term_reverts_and_skills_stay_untouched():
    d = _with_projects()
    d.selected_skills = [
        ap.SelectedSkillGroup(category="Backend", items=["Python", "FastAPI"])
    ]
    h = _pass(d)
    h.selected_projects = [
        ap.SelectedProject(
            name="Alpha", bullets=["Built Alpha for 3 teams", "Wrote Alpha tests"]
        ),  # lost FastAPI
        ap.SelectedProject(name="Beta", bullets=d.selected_projects[1].bullets),
    ]
    _, f = await _run(FakeStructuredLLM([d, _critique(["FastAPI"], []), h]))
    assert f["humanizer_reverted_fields"] == ["proj:Alpha"]
    assert f["final_skills"] == [s.model_dump() for s in d.selected_skills]


# ── floor, stoplist, invented skills, counter noise ─────────────────────────────
def test_work_mode_and_place_words_are_never_keywords():
    got = kc.normalize_terms(
        [
            "Hybrid",
            "remote",
            "On-site",
            "Full-time",
            "Dublin",
            "Ireland",
            "New York",
            "Python",
        ]
    )
    assert got == ["Python"]


def test_missed_but_in_master_is_a_hard_fail_and_percent_is_report_only():
    from services.pack_quality import check_pack
    from tests.fixtures.pack_cases import backend_case

    case = backend_case()
    c = case["content"].model_copy(deep=True)
    c.tailored_summary = "Developer with relevant experience."
    c.selected_skills = []
    for r in c.tailored_experience:
        for b in r.bullets:
            b.text = "Did useful work for the team"
    fails = check_pack(c, master_text=case["master"], structured=case["structured"])
    assert any(f.startswith("missed but in master CV") for f in fails)
    # a true gap alone (Kubernetes) is honest: no coverage-percent failure exists any more
    good = check_pack(
        case["content"], master_text=case["master"], structured=case["structured"]
    )
    assert good == [] and not any("coverage" in f for f in good)


def test_unbacked_skills_are_removed_and_aliases_kept():
    master = "Python, PostgreSQL, AWS (EC2, S3), JavaScript. Built services with no query layer"
    groups = [
        ap.SelectedSkillGroup(
            category="Backend",
            items=["Python", "postgres", "AWS", "js", "SQL", "CI/CD", "Kubernetes"],
        ),
        ap.SelectedSkillGroup(category="Ops", items=["Terraform"]),
    ]
    kept, removed = ap.strip_unbacked_skills(groups, master)
    # SQL is implied by PostgreSQL in the CV; CI/CD, Kubernetes and Terraform are not
    assert [g.items for g in kept] == [["Python", "postgres", "AWS", "js", "SQL"]]
    assert removed == ["CI/CD", "Kubernetes", "Terraform"]


def test_unbacked_tool_sentence_is_removed_from_the_summary():
    summary = (
        "Backend developer building FastAPI services. Strong with SQL and Kubernetes."
    )
    got, bad = ap.strip_unbacked_summary(
        summary, "FastAPI Python", "We need SQL and Kubernetes", "Master summary."
    )
    assert got == "Backend developer building FastAPI services." and set(bad) == {
        "SQL",
        "Kubernetes",
    }
    only_bad, _ = ap.strip_unbacked_summary(
        "Strong with SQL.", "FastAPI", "SQL", "Master summary."
    )
    assert only_bad == "Master summary."


def test_term_counter_splits_slashes_and_knows_aliases_but_stays_strict():
    from services.apply_pack_backstops import new_facts

    before = "Built delivery pipelines and testing for FastAPI and PostgreSQL. Raised coverage to 80%."
    assert (
        new_facts(
            before,
            "Owned delivery/testing and fastapi/postgresql. Raised coverage to 80%.",
        )
        == []
    )
    assert new_facts("Built interfaces with CI/CD.", "Built UI work with CI.") == []
    strict = new_facts(
        before, "Built delivery pipelines with Terraform. Raised coverage to 90%."
    )
    assert "new term: terraform" in strict and "new number: 90%" in strict


@pytest.mark.anyio
async def test_model_writing_a_skill_the_cv_lacks_is_stripped_and_the_gap_stays_honest(
    monkeypatch,
):
    from services.ai_models import ModelFallbackLLM, PickedModel

    draft = _draft(
        tailored_summary="Backend developer shipping FastAPI services. Strong with SQL.",
        selected_skills=[
            ap.SelectedSkillGroup(category="Backend", items=["FastAPI", "SQL", "CI/CD"])
        ],
        cover_letter=_letter(
            gaps_named=["I have not used SQL or CI/CD in production yet."]
        ),
    )
    critique = _critique(["FastAPI"], ["SQL", "CI/CD"])
    fake = FakeStructuredLLM([draft, critique, _pass(draft)])

    async def pick(user, purpose, make):
        return PickedModel(ModelFallbackLLM(fake, None, "apply_pack"), "fake", "fake")

    async def brief(*a, **k):
        return "brief"

    monkeypatch.setattr(ap, "pick_llm", pick)
    monkeypatch.setattr(ap, "generate_job_brief", brief)
    user = {
        "_id": "u",
        "cv": {
            "structured": {
                "name": "Riley",
                "summary": "Backend developer.",
                "experience": [
                    {
                        "company": "Fictional Labs",
                        "title": "Dev",
                        "bullets": [
                            "Built FastAPI services handling 2M requests per day"
                        ],
                    },
                    {
                        "company": "Northwind",
                        "title": "Dev",
                        "bullets": ["Maintained Python ETL jobs feeding 3 dashboards"],
                    },
                ],
                "projects": [],
                "skills": [{"category": "Backend", "items": ["FastAPI", "Python"]}],
            }
        },
    }
    job = {
        "_id": "j",
        "title": "Backend Engineer",
        "company": "Acme",
        "full_text": "We need FastAPI, SQL and CI/CD. " * 20,
    }
    done = None
    async for kind, data in ap.generate_apply_pack_stream(
        job, user, {"score": 8, "matched_strengths": []}
    ):
        if kind == "done":
            done = data
    shipped = [i for g in done["content"]["selected_skills"] for i in g["items"]]
    assert "SQL" not in shipped and "CI/CD" not in shipped and "FastAPI" in shipped
    assert sorted(done["ats"]["skills_stripped"]) == ["CI/CD", "SQL"]
    assert "SQL" not in done["content"]["tailored_summary"]
    assert {"SQL", "CI/CD"} <= set(
        done["ats"]["coverage"]["true_gaps"]
    )  # still a real gap
    assert {"SQL", "CI/CD"} <= set(done["ats"]["missing"])  # and shown as one
    assert "SQL" in done["pack"]  # the report lists it under the missing keywords


def test_a_note_written_into_a_skill_never_ships():
    master = "Python, Power BI, PostgreSQL"
    groups = [
        ap.SelectedSkillGroup(
            category="Tools",
            items=[
                "Power BI (evidenced via dashboard reporting)",
                "PostgreSQL (SQL)",
                "Google Analytics (preferred): not listed in my CV; added to address the JD gap",
                "Python",
            ],
        )
    ]
    kept, removed = ap.strip_unbacked_skills(groups, master)
    assert kept[0].items == ["Power BI", "PostgreSQL", "Python"]
    assert len(removed) == 1 and removed[0].startswith("Google Analytics")


def test_ui_for_interface_passes_check_pack_but_a_jd_tool_does_not():
    from services.pack_quality import check_pack
    from tests.fixtures.pack_cases import junior_case

    case = junior_case()
    c = case["content"].model_copy(deep=True)
    c.tailored_summary = (
        "Junior web developer who built a React UI for a university society."
    )
    kw = dict(
        master_text=case["master"],
        structured=case["structured"],
        jd_text="Build interface features in React and Kubernetes",
    )
    assert not any("ui" in f for f in check_pack(c, **kw))
    c.tailored_summary = (
        "Junior web developer who built a React site and ran Kubernetes clusters."
    )
    assert any("kubernetes" in f for f in check_pack(c, **kw))


# ── quality gate: auto-fix, one retry, ship the best clean version ───────────────
from tests.fixtures.pack_cases import junior_case  # noqa: E402

_LONG = (
    "I built and maintained the Uni Web Society website in React, and I ran weekly coding sessions where "
    "members asked me about components and state. Explaining it to beginners made me clearer about my own "
    "code, and the site is still used by the society today. Handling customer orders at Corner Cafe taught "
    "me to stay calm when the queue gets long and to explain things simply. I like work where I can see who "
    "uses what I build. Keeping that site running through exam weeks taught me to ship small changes often "
    "and to check each one before members see it."
)


def _good_letter(**kw):
    base = dict(
        strongest_match="I build React interfaces.",
        concrete_example=_LONG,
        gaps_named=["Gap: TypeScript on a team. Prep: build a small typed project."],
        close="I would like to help.",
    )
    return ap.CoverLetterParts(**{**base, **kw})


async def _gate_run(
    monkeypatch,
    *,
    letters,
    summary="Junior web developer.",
    notes=(),
    skills=None,
    jd="React JavaScript TypeScript " * 10,
):
    from services.ai_models import ModelFallbackLLM, PickedModel

    case = junior_case()
    d = ap.ApplyPackDraft(
        tailored_summary=summary,
        tailored_experience=case["content"].tailored_experience,
        cover_letter=letters[0],
        honest_notes=list(notes),
        selected_projects=[],
        selected_skills=skills or case["content"].selected_skills,
    )
    crit = ap.ATSCritique(
        ats_alignment_pct=50,
        ats_keywords_matched=["React"],
        ats_keywords_missing=["TypeScript"],
        issues=[],
    )
    llm = FakeStructuredLLM(
        [
            d,
            crit,
            _HumanizerPass(
                tailored_summary=d.tailored_summary,
                tailored_experience=d.tailored_experience,
                cover_letter=letters[0],
            ),
            *letters[1:],
        ]
    )

    async def pick(user, purpose, make):
        return PickedModel(ModelFallbackLLM(llm, None, "apply_pack"), "fake", "fake")

    async def brief(*a, **k):
        return "brief"

    monkeypatch.setattr(ap, "pick_llm", pick)
    monkeypatch.setattr(ap, "generate_job_brief", brief)
    user = {"_id": "u", "cv": {"structured": {"name": "R", **case["structured"]}}}
    job = {
        "_id": "j",
        "title": "Junior Frontend Developer",
        "company": "Brightside Apps",
        "full_text": jd,
    }
    done = None
    async for kind, data in ap.generate_apply_pack_stream(
        job, user, {"score": 7, "matched_strengths": []}
    ):
        if kind == "done":
            done = data
    return done, llm


@pytest.mark.anyio
async def test_gate_trims_a_long_summary_without_a_retry_or_an_error(monkeypatch):
    long_summary = (
        "Junior web developer who builds React sites for small teams. " * 8
    ).strip()
    done, llm = await _gate_run(
        monkeypatch, letters=[_good_letter()], summary=long_summary
    )
    q = done["ats"]["quality"]
    assert "summary too long" in q["before"] and q["after"] == [] and q["retries"] == 0
    assert len(done["content"]["tailored_summary"].split()) <= 60
    assert len(llm.calls) == 3


@pytest.mark.anyio
async def test_gate_retries_the_letter_once_and_ships_the_clean_one(monkeypatch):
    bad = _good_letter(strongest_match="My React work aligns with your needs.")
    done, llm = await _gate_run(monkeypatch, letters=[bad, _good_letter()])
    q = done["ats"]["quality"]
    assert q["retries"] == 1 and q["after"] == [] and len(llm.calls) == 4
    assert "aligns" not in done["pack"].lower()


@pytest.mark.anyio
async def test_gate_ships_the_best_version_when_the_retry_is_no_better(monkeypatch):
    bad = _good_letter(strongest_match="My React work aligns with your needs.")
    worse = _good_letter(
        strongest_match="My React work aligns with your needs and I look forward to it."
    )
    done, llm = await _gate_run(monkeypatch, letters=[bad, worse])
    q = done["ats"]["quality"]
    assert q["retries"] == 1 and len(llm.calls) == 4  # never a second retry
    assert (
        done["content"]["cover_letter"]["strongest_match"] == bad.strongest_match
    )  # fewest faults wins


@pytest.mark.anyio
async def test_a_failing_gate_never_blocks_the_pack(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("check exploded")

    monkeypatch.setattr(ap, "check_pack", boom)
    done, _ = await _gate_run(monkeypatch, letters=[_good_letter()])
    assert done["pack"] and done["ats"]["quality"]["after"] == []


# prompt-internal words ------------------------------------------------------------
@pytest.mark.anyio
async def test_internal_words_in_notes_are_rewritten_and_in_the_letter_trigger_the_retry(
    monkeypatch,
):
    leaky = _good_letter(close="I would like to help, as my MASTER CV shows.")
    notes = ["Git is not in the MASTER CV skills.", "The humanizer could not fix this."]
    done, llm = await _gate_run(
        monkeypatch, letters=[leaky, _good_letter()], notes=notes
    )
    q = done["ats"]["quality"]
    assert q["retries"] == 1 and q["after"] == []
    shown = " ".join(
        done["content"]["honest_notes"] + done["content"]["ats_fixes"]
    ).lower()
    assert "master" not in shown and "humanizer" not in shown and "your cv" in shown
    shown = " ".join(
        [done["content"]["tailored_summary"], done["content"]["cover_letter"]["close"]]
    ).lower()
    assert "master" not in shown


def test_internal_words_are_detected_everywhere_they_can_leak():
    from services.pack_quality import check_pack, internal_words

    assert internal_words("see KEEP_TERMS and the backstop, MASTER CV, R2") == [
        "backstop",
        "keep_terms",
        "master cv",
        "r2",
    ]
    assert internal_words("I hold a Master's degree and run a master branch") == []
    case = junior_case()
    c = case["content"].model_copy(deep=True)
    c.honest_notes = ["left as-is due to MASTER CV constraint"]
    c.ats_fixes = ["Passed to the humanizer"]
    fails = check_pack(c, master_text=case["master"], structured=case["structured"])
    assert (
        "internal word in notes: master cv" in fails
        and "internal word in fixes: humanizer" in fails
    )


# concept words versus tools -----------------------------------------------------------
def test_concept_words_implied_by_a_tool_in_the_cv_are_allowed_everywhere():
    from services.pack_quality import check_pack
    from tests.fixtures.pack_cases import backend_case

    case = backend_case()  # master has GitHub Actions, FastAPI, PostgreSQL
    c = case["content"].model_copy(deep=True)
    c.tailored_summary = "Backend developer with CI exposure, REST API work and strong SQL on PostgreSQL."
    c.selected_skills.append(
        ap.SelectedSkillGroup(category="Practices", items=["CI/CD", "REST", "SQL"])
    )
    c.tailored_experience[0].bullets[0].text += " using CI/CD"
    fails = check_pack(c, master_text=case["master"], structured=case["structured"])
    assert not any("invented" in f for f in fails), fails
    # skill stripping and coverage use the same rule
    groups = [
        ap.SelectedSkillGroup(category="Practices", items=["CI/CD", "REST", "SQL"])
    ]
    kept, removed = ap.strip_unbacked_skills(groups, case["master"])
    assert removed == [] and kc.coverage(
        ["CI/CD", "REST API design", "SQL"],
        cv_text="GitHub Actions FastAPI PostgreSQL",
        letter_text="",
        master_text=case["master"],
    )["in_cv"] == ["CI/CD", "REST API design", "SQL"]


def test_a_named_tool_the_cv_lacks_stays_forbidden_everywhere():
    from services.pack_quality import check_pack
    from tests.fixtures.pack_cases import backend_case

    case = backend_case()
    c = case["content"].model_copy(deep=True)
    c.tailored_summary = (
        "Backend developer with CI exposure and Kubernetes in production."
    )
    fails = check_pack(c, master_text=case["master"], structured=case["structured"])
    assert any("invented (cv)" in f and "kubernetes" in f for f in fails)
    kept, removed = ap.strip_unbacked_skills(
        [ap.SelectedSkillGroup(category="Ops", items=["Kubernetes", "Terraform"])],
        case["master"],
    )
    assert kept == [] and removed == ["Kubernetes", "Terraform"]
    # a concept needs its tool: no CI tool in the CV, no CI/CD
    assert ap.strip_unbacked_skills(
        [ap.SelectedSkillGroup(category="P", items=["CI/CD", "SQL"])], "Python, FastAPI"
    )[1] == ["CI/CD", "SQL"]


# cover letter body --------------------------------------------------------------------
def test_letter_body_naming_a_tool_the_cv_lacks_is_a_letter_fault():
    from services.pack_fix import letter_faults
    from services.pack_quality import check_pack
    from tests.fixtures.pack_cases import backend_case

    case = backend_case()
    c = case["content"].model_copy(deep=True)
    kw = dict(master_text=case["master"], structured=case["structured"])
    c.cover_letter.concrete_example += (
        " I have also deployed to Terraform managed Kubernetes clusters."
    )
    fails = check_pack(c, **kw)
    assert letter_faults(fails) and any("invented (letter)" in f for f in fails)
    # the same tools inside a gap sentence stay free
    ok = case["content"].model_copy(deep=True)
    ok.cover_letter.gaps_named = [
        "I have not used Terraform or Kubernetes in production."
    ]
    assert not any("invented" in f for f in check_pack(ok, **kw))


@pytest.mark.anyio
async def test_letter_naming_a_missing_tool_gets_one_retry_not_a_strip(monkeypatch):
    bad = _good_letter(
        close="I would like to help, and I already run Kubernetes clusters."
    )
    done, llm = await _gate_run(monkeypatch, letters=[bad, _good_letter()])
    q = done["ats"]["quality"]
    assert (
        q["retries"] == 1
        and "kubernetes" in " ".join(q["before"]).lower()
        and q["after"] == []
    )
    assert "Kubernetes clusters" not in done["pack"]


# ── port: exact JD spelling, reverse skill trace, minimum bullets ─────────────────
JD_SP = "We use React.js, Node.js, Next.js, PostgreSQL, CI/CD, LLMs and REST APIs. Kubernetes is a plus."
CV_SP = "Built ReactJS UIs on Postgres with NextJS, node services, CICD pipelines and LLM features. REST API work."
TERMS_SP = [
    "React.js",
    "Node.js",
    "Next.js",
    "PostgreSQL",
    "CI/CD",
    "LLMs",
    "REST APIs",
]


def test_spelling_mismatch_is_found_for_every_variant_the_cv_really_has():
    got = dict(kc.spelling_mismatches(TERMS_SP, JD_SP, CV_SP, CV_SP))
    assert got == {
        "ReactJS": "React.js",
        "node": "Node.js",
        "NextJS": "Next.js",
        "Postgres": "PostgreSQL",
        "CICD": "CI/CD",
        "LLM": "LLMs",
        "REST API": "REST APIs",
    }


def test_spelling_never_respells_into_a_claim_the_cv_lacks():
    # master has Postgres but not Next.js: the Next.js term must not be touched or created
    master = "Built services on Postgres"
    assert kc.spelling_mismatches(
        ["Next.js", "PostgreSQL"],
        JD_SP,
        "Built on Postgres. Used Next at lunch.",
        master,
    ) == [("Postgres", "PostgreSQL")]
    # a tool that only implies a concept is not a variant: GitHub Actions stays GitHub Actions
    assert (
        kc.spelling_mismatches(
            ["CI/CD"],
            JD_SP,
            "Ran GitHub Actions pipelines",
            "Ran GitHub Actions pipelines",
        )
        == []
    )
    # the JD spelling already present anywhere in the text: nothing to fix
    assert (
        kc.spelling_mismatches(
            ["PostgreSQL"], JD_SP, "PostgreSQL and Postgres", "PostgreSQL and Postgres"
        )
        == []
    )


def test_respell_fixes_prose_once_and_skills_whole_and_leaves_plural_prose_alone():
    from services.pack_fix import autofix

    case = backend_case_for_spelling()
    c, fails = case
    fixed, applied = autofix(c, fails, master_cv=MASTER_SP, structured=STRUCT_SP)
    skills = [i for g in fixed.selected_skills for i in g.items]
    assert "PostgreSQL" in skills and "Postgres" not in skills
    text = fixed.tailored_summary + " ".join(
        b.text for r in fixed.tailored_experience for b in r.bullets
    )
    assert (
        "Next.js" in text and "REST API" in text and "REST APIs" not in text
    )  # plural-only: left natural in prose
    assert any(a.startswith("spelling: Postgres -> PostgreSQL") for a in applied)


MASTER_SP = "Fictional Labs Built NextJS apps on Postgres with REST API work. Skills Postgres Docker"
STRUCT_SP = {
    "experience": [
        {
            "company": "Fictional Labs",
            "bullets": [
                "Built NextJS apps on Postgres with REST API work",
                "Shipped Docker images",
                "Wrote tests",
            ],
        }
    ],
    "projects": [],
    "skills": [{"category": "Backend", "items": ["Postgres", "Docker"]}],
}


def backend_case_for_spelling():
    from services.pack_quality import check_pack

    c = ap.ApplyPackContent(
        ats_alignment_pct=0,
        ats_keywords_matched=["Next.js", "PostgreSQL", "REST APIs"],
        ats_keywords_missing=[],
        tailored_summary="Developer shipping NextJS apps.",
        tailored_experience=[
            _role(
                "Fictional Labs",
                "Built NextJS apps on Postgres with REST API work",
                "Shipped Docker images",
                "Wrote tests",
            )
        ],
        cover_letter=_letter(),
        selected_skills=[
            ap.SelectedSkillGroup(category="Backend", items=["Postgres", "Docker"])
        ],
    )
    fails = check_pack(
        c,
        master_text=MASTER_SP,
        structured=STRUCT_SP,
        jd_text="We use Next.js, PostgreSQL and REST APIs.",
    )
    assert any(f.startswith("spelling mismatch") for f in fails)
    return c, fails


def test_a_tool_named_in_a_bullet_but_missing_from_skills_is_added_if_real():
    from services.pack_fix import autofix
    from services.pack_quality import check_pack

    structured = {
        "experience": [
            {
                "company": "Fictional Labs",
                "bullets": [
                    "Built services in FastAPI with Docker",
                    "Wrote tests",
                    "Shipped weekly",
                ],
            }
        ],
        "projects": [],
        "skills": [{"category": "Backend", "items": ["FastAPI", "Docker", "Redis"]}],
    }
    master = "Fictional Labs Built services in FastAPI with Docker Wrote tests Shipped weekly FastAPI Docker Redis"
    c = ap.ApplyPackContent(
        ats_alignment_pct=0,
        ats_keywords_matched=[],
        ats_keywords_missing=[],
        tailored_summary="Backend developer.",
        tailored_experience=[
            _role(
                "Fictional Labs",
                "Built services in FastAPI with Docker",
                "Wrote tests",
                "Shipped weekly",
            )
        ],
        cover_letter=_letter(),
        selected_skills=[ap.SelectedSkillGroup(category="Backend", items=["FastAPI"])],
    )
    fails = check_pack(c, master_text=master, structured=structured)
    assert "skill in bullets but not in Skills: Docker" in fails and not any(
        "Redis" in f for f in fails
    )  # Redis is not named in the text
    fixed, _ = autofix(c, fails, master_cv=master, structured=structured)
    assert [i for g in fixed.selected_skills for i in g.items] == ["FastAPI", "Docker"]


def test_autofix_never_takes_a_role_or_project_below_its_minimum():
    from services.pack_fix import autofix

    structured = {
        "experience": [
            {
                "company": "Fictional Labs",
                "bullets": [
                    "Built billing in FastAPI",
                    "Wrote unit tests",
                    "Shipped weekly releases",
                ],
            }
        ],
        "projects": [
            {
                "name": "Shop",
                "bullets": [
                    "Built a checkout",
                    "Added search",
                    "Wrote docs",
                    "Set up CI",
                ],
            }
        ],
        "skills": [],
    }
    c = ap.ApplyPackContent(
        ats_alignment_pct=0,
        ats_keywords_matched=[],
        ats_keywords_missing=[],
        tailored_summary="Developer.",
        tailored_experience=[
            _role(
                "Fictional Labs",
                "Invented Terraform platform work",
                "Wrote unit tests",
                "Shipped weekly releases",
            )
        ],
        cover_letter=_letter(),
        selected_projects=[
            ap.SelectedProject(
                name="Shop",
                bullets=[
                    "Ran Kubernetes for the shop",
                    "Added search",
                    "Wrote docs",
                    "Set up CI",
                ],
            )
        ],
    )
    fails = [
        "invented (cv): new term: terraform",
        "invented (cv): new term: kubernetes",
    ]
    fixed, applied = autofix(
        c,
        fails,
        master_cv="Built billing in FastAPI Wrote unit tests Shipped weekly releases",
        structured=structured,
    )
    role = fixed.tailored_experience[0]
    assert len(role.bullets) == 3 and not any(
        "Terraform" in b.text for b in role.bullets
    )
    assert (
        role.bullets[0].text == "Built billing in FastAPI"
    )  # the CV's own wording came back
    proj = fixed.selected_projects[0]
    assert len(proj.bullets) == 4 and not any("Kubernetes" in b for b in proj.bullets)


# ── AI-tell detector ──────────────────────────────────────────────────────────────────
from services.ai_tells import find_tells  # noqa: E402


def _tells(**kw):
    base = dict(summary="", roles=[], projects=[], letter_parts=[])
    return [(w, k) for w, k, _ in find_tells(**{**base, **kw})]


@pytest.mark.parametrize(
    "text,kind",
    [
        ("It is not just a dashboard, but a decision engine.", "not-X-but-Y"),
        ("The tool isn't a report, it's a conversation.", "not-X-but-Y"),
        (
            "Rebuilt the billing service, ensuring reliable invoicing.",
            "participle tail",
        ),
        ("Shipped the portal, showcasing the team's skill.", "participle tail"),
        ("Automated the nightly export, no guessing.", "tailing negation"),
        ("Moved the job to a queue, with no manual steps.", "tailing negation"),
        ("Leveraged FastAPI to build the API.", "banned word"),
        ("Spearheaded the migration.", "banned word"),
        ("Built a robust and seamless pipeline.", "banned word"),
        ("A testament to the team, pivotal to delivery.", "banned word"),
    ],
)
def test_each_strong_tell_is_caught_in_a_bullet(text, kind):
    assert ("cv", kind) in _tells(roles=[[text]])


def test_staccato_and_same_length_bullets_are_caught():
    assert ("letter", "staccato run") in _tells(
        letter_parts=["I build things. I ship fast. I learn quick. I care."]
    )
    same = [
        [
            "Built the billing API in FastAPI",
            "Wrote unit tests for the API",
            "Shipped the weekly release",
            "Fixed the nightly export job",
        ]
    ]
    assert ("cv", "same-length bullets") in _tells(roles=same)


def test_honest_and_plain_writing_is_not_flagged():
    clean = [
        "I have not used Kubernetes in production, but my Docker deployments run on managed hosts.",
        "It is not a perfect fit on paper, but I learn quickly.",
        "Cut page load from 4 seconds to 1.5 by caching the product list.",
        "I wrote the service last year. It was slow. I rewrote the queries and the run dropped to 35 minutes.",
    ]
    assert _tells(letter_parts=clean) == []
    varied = [
        [
            "Built the billing API in FastAPI and added retries for failed charges",
            "Wrote tests",
            "Moved the nightly export from cron to a queue so retries stopped paging people",
            "Fixed a rounding bug",
        ]
    ]
    assert _tells(roles=varied) == []


def test_the_good_fixture_packs_have_no_tells():
    from services.pack_quality import check_pack
    from tests.fixtures.pack_cases import backend_case, junior_case

    for make in (backend_case, junior_case):
        c = make()
        assert not [
            f
            for f in check_pack(
                c["content"], master_text=c["master"], structured=c["structured"]
            )
            if f.startswith("ai tell")
        ]


@pytest.mark.anyio
async def test_a_cv_tell_gets_one_wording_retry_and_the_clean_version_ships(
    monkeypatch,
):
    from services.apply_pack_graph import _HumanizerPass

    case = junior_case()
    tell = ap.TailoredBullet(
        text="Built the society website with React, ensuring reliable access",
        has_real_metric=False,
    )
    exp = [
        case["content"]
        .tailored_experience[0]
        .model_copy(
            update={
                "bullets": [tell, case["content"].tailored_experience[0].bullets[1]]
            }
        ),
        case["content"].tailored_experience[1],
    ]
    fixed = [
        case["content"].tailored_experience[0],
        case["content"].tailored_experience[1],
    ]

    from services.ai_models import ModelFallbackLLM, PickedModel

    d = ap.ApplyPackDraft(
        tailored_summary="Junior web developer.",
        tailored_experience=exp,
        cover_letter=_good_letter(),
        selected_projects=[],
        selected_skills=case["content"].selected_skills,
    )
    crit = ap.ATSCritique(
        ats_alignment_pct=50,
        ats_keywords_matched=["React"],
        ats_keywords_missing=["TypeScript"],
        issues=[],
    )
    hum = _HumanizerPass(
        tailored_summary=d.tailored_summary,
        tailored_experience=exp,
        cover_letter=d.cover_letter,
    )
    retry = _HumanizerPass(
        tailored_summary=d.tailored_summary,
        tailored_experience=fixed,
        cover_letter=d.cover_letter,
    )
    llm = FakeStructuredLLM([d, crit, hum, retry])

    async def pick(user, purpose, make):
        return PickedModel(ModelFallbackLLM(llm, None, "apply_pack"), "fake", "fake")

    async def brief(*a, **k):
        return "brief"

    monkeypatch.setattr(ap, "pick_llm", pick)
    monkeypatch.setattr(ap, "generate_job_brief", brief)
    user = {"_id": "u", "cv": {"structured": {"name": "R", **case["structured"]}}}
    job = {
        "_id": "j",
        "title": "Junior Frontend Developer",
        "company": "Brightside Apps",
        "full_text": "React JavaScript TypeScript " * 10,
    }
    done = None
    async for kind, data in ap.generate_apply_pack_stream(
        job, user, {"score": 7, "matched_strengths": []}
    ):
        if kind == "done":
            done = data
    q = done["ats"]["quality"]
    assert (
        any(f.startswith("ai tell (cv)") for f in q["before"])
        and q["retries"] == 1
        and len(llm.calls) == 4
    )
    assert not any(f.startswith("ai tell") for f in q["after"])
    assert "ensuring" not in done["pack"]


# ── PDF parser checks ─────────────────────────────────────────────────────────────────
import shutil  # noqa: E402

from services.apply_pack_backstops import (
    check_pdf_bytes,
    find_source_issues,
)  # noqa: E402
from services.pdf_compile import compile_tex_to_pdf  # noqa: E402

from services.pdf_compile import TECTONIC_BIN  # noqa: E402

needs_tools = pytest.mark.skipif(
    not (
        shutil.which("pdftotext") and shutil.which("pdffonts") and TECTONIC_BIN.exists()
    ),
    reason="poppler or backend/bin/tectonic not installed",
)


def _doc(body, preamble=r"\clubpenalty=10000 \widowpenalty=10000"):
    return (
        "\\documentclass{article}\n"
        + preamble
        + "\n\\begin{document}\n"
        + body
        + "\n\\end{document}\n"
    )


def test_source_checks_flag_unescaped_specials_and_missing_widow_control_only():
    assert find_source_issues(_doc("R\\&D 100\\% \\#1 snake\\_case")) == []
    assert (
        find_source_issues(
            _doc("% a comment line\nSee \\href{https://x.test/a_b?c=1&d=2}{site}")
        )
        == []
    )
    for bad in ("R&D", "ratio 50% done", "item #1", "snake_case"):
        assert find_source_issues(_doc(bad)) == ["unescaped_special"], bad
    assert "no_widow_control" in find_source_issues(_doc("ok", preamble=""))


def test_every_built_in_template_has_widow_and_club_control_and_clean_source():
    from services import cv_latex_boilerplate as bp

    for preset in ("slate", "classic", "compact", "technical"):
        user = {
            "name": "Riley Quinn",
            "cv_template_preset": preset,
            "cv": {
                "structured": {
                    "name": "Riley Quinn",
                    "email": "riley@example.com",
                    "summary": "Backend developer & tester, 100% remote_ready.",
                    "experience": [
                        {
                            "company": "Fict & Co",
                            "title": "Dev",
                            "start": "2020",
                            "end": "Present",
                            "bullets": [
                                "Cut cost by 40% in the R&D team",
                                "Used snake_case #tags",
                            ],
                        }
                    ],
                    "skills": [],
                    "projects": [],
                    "education": [],
                }
            },
        }
        tex = bp.personalize_boilerplate(user)
        assert find_source_issues(tex) == [], (preset, find_source_issues(tex))


@needs_tools
def test_a_real_compiled_cv_passes_every_parser_check():
    from tests.fixtures.pack_cases import backend_case
    from services import cv_latex_boilerplate as bp

    c = backend_case()
    st = {
        "name": "Riley Quinn",
        "email": "riley@example.com",
        "phone": "+353 1 000 0000",
        "location": "Dublin",
        "summary": "Backend developer.",
        "education": [],
        **c["structured"],
    }
    for e in st["experience"]:
        e.update(title="Developer", start="2021", end="Present")
    user = {"name": "Riley Quinn", "cv": {"structured": st}}
    pdf, over, dropped, warns = bp.compile_apply_pack_cv_pdf(
        user, {"title": "Dev", "company": "Acme"}, c["content"]
    )
    assert warns == [] and not over


@needs_tools
def test_contact_text_and_heading_order_are_checked_on_the_real_pdf():
    pdf, pages = compile_tex_to_pdf(
        _doc(
            "{\\Large Riley Quinn}\n\n riley@example.com\n\n\\section*{Summary}\nHello.\n\n\\section*{Skills}\nPython."
        )
    )
    ok = check_pdf_bytes(
        pdf,
        page_count=pages,
        expect={"contact": ["riley@example.com"], "headings": ["Summary", "Skills"]},
    )
    assert ok == []
    assert "contact_missing" in check_pdf_bytes(
        pdf,
        page_count=pages,
        expect={"contact": ["nobody@example.com"], "headings": []},
    )
    assert "reading_order" in check_pdf_bytes(
        pdf, page_count=pages, expect={"contact": [], "headings": ["Skills", "Summary"]}
    )


@needs_tools
def test_type3_fonts_and_a_page_two_that_opens_mid_bullet_are_caught(monkeypatch):
    import subprocess as sp

    pdf, pages = compile_tex_to_pdf(
        _doc("Hello world, this is a plain document with enough text to extract.")
    )
    real = sp.run

    def fake(cmd, *a, **k):
        if cmd[0] == "pdffonts":
            return sp.CompletedProcess(
                cmd, 0, "name type\n----\nABCDEF+Foo Type 3 yes no no 4 0\n", ""
            )
        return real(cmd, *a, **k)

    monkeypatch.setattr("services.apply_pack_backstops.subprocess.run", fake)
    assert "type3_font" in check_pdf_bytes(pdf, page_count=pages)
    monkeypatch.undo()
    long = "\n\n".join(
        "\\noindent Paragraph %d of text that fills the page nicely." % i
        for i in range(120)
    )
    pdf2, pages2 = compile_tex_to_pdf(_doc(long, preamble=""))
    assert pages2 > 1 and "page_overflow" in check_pdf_bytes(pdf2, page_count=pages2)


@needs_tools
def test_page_two_opening_mid_sentence_is_flagged():
    words = " ".join(f"word{i}" for i in range(3000)).replace("word", "alpha")
    pdf, pages = compile_tex_to_pdf(_doc("\\noindent " + words, preamble=""))
    assert pages > 1
    assert "page2_mid_bullet" in check_pdf_bytes(pdf, page_count=pages)


@pytest.mark.anyio
async def test_a_draft_with_no_result_is_retried_once_before_any_error():
    d = _draft()
    llm = FakeStructuredLLM([None, d, _critique(["FastAPI"], []), _pass(d)])
    _, f = await _run(llm)
    assert (
        f["final_summary"] and len(llm.calls) == 4
    )  # draft, draft retry, ats, humanize


def test_case_only_difference_on_a_plain_word_is_not_a_spelling_fix():
    jd = "Experience presenting to stakeholders. TypeScript preferred."
    assert (
        kc.spelling_mismatches(
            ["presenting"], jd, "Presenting results", "Presenting results"
        )
        == []
    )
    assert kc.spelling_mismatches(
        ["TypeScript"], jd, "Typescript apps", "Typescript apps"
    ) == [("Typescript", "TypeScript")]


def test_term_list_always_holds_the_own_skills_the_jd_names():
    jd = "Strong Excel and SQL. Power BI a plus. Report on campaign performance."
    got = kc.with_master_skills(
        ["campaign performance"], jd, ["Excel", "SQL", "Power BI", "Rust", "Postgres"]
    )
    assert got == [
        "campaign performance",
        "Excel",
        "SQL",
        "Power BI",
    ]  # Rust is not in the JD
    assert kc.with_master_skills(["SQL"], jd, ["SQL"]) == ["SQL"]  # no duplicate


def test_terms_are_tools_skills_methods_and_certifications_only():
    jd = "Marketing Data Analyst. Build dashboards, report on campaign performance, present to stakeholders. Strong Excel and SQL. Google Analytics, Power BI. AWS Certified Cloud Practitioner. Agile delivery. Python (pandas). Presenting to stakeholders."
    own = ["Excel", "SQL", "Stakeholder reporting", "Presenting"]
    terms = [
        "Marketing Data Analyst",
        "build dashboards",
        "campaign performance",
        "Excel",
        "SQL",
        "Google Analytics",
        "Power BI",
        "AWS Certified Cloud Practitioner",
        "Agile",
        "Python",
        "pandas",
        "presenting to stakeholders",
        "marketing analytics role",
        "data analysis",
    ]
    got = kc.skill_terms(
        terms, jd_text=jd, title="Marketing Data Analyst", own_skills=own
    )
    assert got == [
        "Excel",
        "SQL",
        "Google Analytics",
        "Power BI",
        "AWS Certified Cloud Practitioner",
        "Agile",
        "Python",
        "pandas",
        "data analysis",
    ]


def test_a_skill_the_candidate_lists_survives_even_with_a_duty_word():
    got = kc.skill_terms(
        ["stakeholder reporting"],
        jd_text="Stakeholder reporting is key.",
        title="Analyst",
        own_skills=["Stakeholder reporting"],
    )
    assert got == ["stakeholder reporting"]


def test_a_trailing_period_does_not_make_a_duplicate_term():
    assert kc.normalize_terms(["Google Analytics", "Google Analytics.", "Node.js"]) == [
        "Google Analytics",
        "Node.js",
    ]


def test_plural_only_difference_on_a_plain_word_is_not_a_spelling_fault_but_acronym_plurals_still_are():
    jd = "Work with stakeholders. Design REST APIs."
    assert (
        kc.spelling_mismatches(
            ["stakeholders"],
            jd,
            "Briefed stakeholder groups",
            "Briefed stakeholder groups",
        )
        == []
    )
    assert kc.spelling_mismatches(
        ["REST APIs"], jd, "Built REST API endpoints", "Built REST API endpoints"
    ) == [("REST API", "REST APIs")]


def test_a_lone_duty_noun_is_not_a_term():
    assert kc.skill_terms(
        ["stakeholders", "experience", "SQL"],
        jd_text="stakeholders experience SQL",
        title="Analyst",
        own_skills=[],
    ) == ["SQL"]
