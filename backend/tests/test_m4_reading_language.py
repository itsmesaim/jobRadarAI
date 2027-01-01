# ruff: noqa: F811  (pytest fixtures imported from other test files)
"""Batch M4: the language and date in prompts, odd answers, added facts, CV sections."""

import json
from types import SimpleNamespace

import pytest

from services import apply_pack as ap
from services import claim_check as cc
from services import cv_latex_boilerplate as latex
from services import cv_parser, jd_extract, job_chat, rating, text_cleanup
from services.apply_pack_backstops import new_facts, validate_notes
from services.user_time import user_today
from tests import test_pack_end_to_end as e2e
from tests.conftest import FakeChatLLM
from tests.redteam_fake import PROMPTS
from tests.test_m3_cv_packs import run_pack  # noqa: F401
from tests.test_main_app import real_app  # noqa: F401
from tests.test_refunds import client  # noqa: F401

pytestmark = pytest.mark.anyio

# ── P12: English only, and no true sentence lost ───────────────────────────

GERMAN_CV = {
    "name": "Jana Muster",
    "summary": "Softwareentwicklerin mit fünf Jahren Erfahrung in der Entwicklung von "
    "Zahlungssystemen und der Betreuung von Kunden.",
    "skills": [{"category": "Backend", "items": ["Python", "FastAPI", "Docker"]}],
    "experience": [
        {
            "title": "Entwicklerin",
            "company": "Acme",
            "start": "2021",
            "end": "Present",
            "bullets": [
                "Leitete ein Team von vier Personen und war für die Berichte der Kunden zuständig.",
                "REST APIs mit Python und FastAPI für das Team der Abrechnung gebaut.",
            ],
        }
    ],
}
GERMAN_JD = (
    "Wir suchen eine Entwicklerin für die Entwicklung von Zahlungssystemen mit Python und "
    "FastAPI. Sie haben Erfahrung mit Docker und arbeiten eng mit den Kunden zusammen. "
    "Kenntnisse in Kubernetes sind von Vorteil und Berichte schreiben Sie gern. "
) * 4


def test_the_language_of_a_text_is_told():
    from services.language import looks_english

    assert looks_english(e2e.JD) and looks_english("") and looks_english("Python, Go")
    assert looks_english(json.dumps(e2e.CV))
    assert not looks_english(GERMAN_JD)
    assert not looks_english(json.dumps(GERMAN_CV, ensure_ascii=False))
    for text in (
        "Nous recherchons une développeuse pour notre équipe et vous aimez les données.",
        "Buscamos una persona para el equipo con experiencia en los datos y las ventas.",
        "Szukamy osoby do pracy w zespole oraz z doświadczeniem na budowie dla klientów.",
        "Мы ищем разработчика в нашу команду",
    ):
        assert not looks_english(text), text


def test_a_true_german_summary_sentence_is_kept():
    summary = (
        "Entwicklerin mit Erfahrung in der Entwicklung von Systemen für Kunden. "
        "Ich schreibe die Berichte und die Stelle passt zu mir."
    )
    master = "Entwicklung von Systemen und der Betreuung von Kunden mit Python."
    kept, removed = ap.strip_unbacked_summary(summary, master, GERMAN_JD)
    assert kept == summary and removed == []


def test_an_invented_tool_is_still_found_in_german_text():
    before = "Systeme mit Python und der Hilfe von Kollegen für die Kunden gebaut."
    after = "Systeme mit Python und PostgreSQL für die Kunden der Firma gebaut."
    assert new_facts(before, after) == ["new term: postgresql"]


def test_a_german_note_is_kept():
    note = "Zeigen Sie im Gespräch, wie die Berichte und die Stelle zu der Erfahrung passen."
    assert validate_notes([note], "Erfahrung mit der Entwicklung von Systemen") == (
        [note],
        [],
    )


async def test_a_translated_cv_keeps_every_true_line(run_pack):
    translated = [
        "Led a team of four people and was responsible for customer reports.",
        "Built REST APIs with Python and FastAPI for the billing team.",
    ]
    summary = "Software developer with five years of experience in Payment systems."

    def answer(schema, human):
        if schema is ap.ApplyPackCvOnly:
            base = e2e._previous()
            return ap.ApplyPackCvOnly(
                tailored_summary=summary,
                tailored_experience=[
                    {
                        "company": "Acme",
                        "bullets": [
                            {"text": t, "has_real_metric": False} for t in translated
                        ],
                    }
                ],
                selected_skills=base["selected_skills"],
                selected_projects=[],
                honest_notes=[],
            )
        if schema is cc.Attribution:
            lines = dict(zip(translated, (["E1.1"], ["E1.2"])))
            import re

            return cc.Attribution(
                claims=[
                    cc.ClaimSources(claim_id=c, source_ids=lines.get(text, ["S"]))
                    for c, text in re.findall(r"^(\w\d+) \(\w+\): (.*)$", human, re.M)
                ]
            )

    done = await run_pack(
        "cv", answer=answer, job={"full_text": GERMAN_JD}, cv={"structured": GERMAN_CV}
    )
    content = done["content"]
    assert content["tailored_summary"] == summary
    (role,) = content["tailored_experience"]
    assert [b["text"] for b in role["bullets"]] == translated
    told = "\n".join(done["ats"]["warnings"])
    assert "job post is not in English" in told and "Your CV is not in English" in told


async def test_an_english_pack_says_nothing_about_language(run_pack):
    done = await run_pack("cover")
    assert "not in English" not in "\n".join(done["ats"]["warnings"])


async def test_pack_prompts_have_the_language_and_the_date(run_pack):
    await run_pack("cover")
    draft = next(h for s, h in PROMPTS if "CURRENT LETTER" in h)
    assert "write in English" in draft and "another language" in draft
    assert f"Today is {user_today({}).isoformat()}" in draft


def test_every_writing_prompt_names_its_language():
    from services.calibration import CALIBRATION_SYSTEM_PROMPT

    for prompt in (
        rating.RATING_SYSTEM_PROMPT,
        rating.ROAST_SYSTEM_PROMPT,
        ap.DRAFT_SYSTEM_PROMPT,
        ap.ATS_CRITIQUE_SYSTEM_PROMPT,
        ap.ATS_REVISION_SYSTEM_PROMPT,
        job_chat._SYSTEM,
        CALIBRATION_SYSTEM_PROMPT,
    ):
        assert "in English" in prompt
    # these copy the user's or the employer's words
    for prompt in (
        cv_parser.SYSTEM_PROMPT,
        text_cleanup.SYSTEM_PROMPT,
        jd_extract._LLM_PROMPT,
    ):
        assert "ever translate" in prompt


async def test_the_chat_is_told_todays_date(mongo_db, monkeypatch):
    seen = []

    class Model(FakeChatLLM):
        def with_structured_output(self, *a, **k):
            return self

        async def ainvoke(self, messages, **k):
            seen.append("\n".join(m.content for m in messages))
            raise RuntimeError("enough")

    async def pick(*a, **k):
        return SimpleNamespace(llm=Model(""), provider="openai", model="fake")

    monkeypatch.setattr(job_chat, "pick_llm", pick)
    user = {"_id": "u", "cv": {"structured": e2e.CV}}
    try:
        await job_chat.reply_to_job_chat(
            job=e2e.JOB,
            user=user,
            rating={"score": 8},
            message="How many years do I have?",
        )
    except RuntimeError:
        pass
    assert f"Today is {user_today(user).isoformat()}" in seen[0]


# ── P14: odd answers when a CV is read ─────────────────────────────────────

CV_TEXT = """Riley Tester
Engineer at Acme, 2021 - Present
Built REST APIs in Python.
Skills: Python, FastAPI
"""
ANSWER = {
    "name": "Riley Tester",
    "summary": None,
    "links": None,
    "skills": [{"category": "Backend", "items": ["Python", "FastAPI"]}],
    "experience": [
        {
            "title": "Engineer",
            "company": "Acme",
            "start": "2021",
            "end": "Present",
            "bullets": ["Built REST APIs in Python."],
        }
    ],
    "projects": [],
    "education": [],
    "languages": [],
    "certifications": [],
}


@pytest.fixture
def read_cv(monkeypatch):
    async def run(content, text=CV_TEXT):
        class Model:
            async def ainvoke(self, messages):
                return SimpleNamespace(content=content)

        async def pick(*a, **k):
            return SimpleNamespace(llm=Model(), provider="fake", model="fake")

        monkeypatch.setattr(cv_parser, "pick_llm", pick)
        return (await cv_parser.process_cv(text.encode(), "txt"))[1]

    return run


@pytest.mark.parametrize(
    "content",
    [
        "Here is the JSON:\n" + json.dumps(ANSWER),
        "I used {braces} here.\n```json\n" + json.dumps(ANSWER) + "\n```\nDone.",
        json.dumps([ANSWER]),
        [{"type": "text", "text": json.dumps(ANSWER)}],
        [{"type": "thinking", "thinking": "hm"}, json.dumps(ANSWER)],
    ],
    ids=["text first", "braces and fences", "in a list", "blocks", "mixed blocks"],
)
async def test_an_odd_answer_still_gives_the_cv(read_cv, content):
    cv = await read_cv(content)
    assert cv["name"] == "Riley Tester"
    assert cv["experience"][0]["bullets"] == ["Built REST APIs in Python."]


async def test_null_and_wrong_lists_do_not_break_later_pages(read_cv):
    odd = {
        **ANSWER,
        "skills": {"Backend": ["Python", None], "Tools": "FastAPI, Docker"},
        "experience": [
            None,
            {**ANSWER["experience"][0], "start": 2021, "bullets": None},
            {"title": "Intern", "company": "Initech", "bullets": "One line."},
        ],
        "projects": [{"name": "Shop", "tech": None, "bullets": None}],
        "education": None,
        "languages": [{"language": "English", "level": "native"}],
        "certifications": None,
    }
    cv = await read_cv(json.dumps(odd))
    assert [e["bullets"] for e in cv["experience"]] == [[], ["One line."]]
    assert cv["experience"][0]["start"] == "2021"
    assert cv["projects"][0]["tech"] == [] and cv["education"] == []
    assert cv_parser.flatten_skills(cv["skills"]) == ["Python", "FastAPI", "Docker"]
    assert cv["languages"] == ["English, native"] and cv["links"] == {}
    user = {"cv": {"structured": cv}}
    assert "Initech" in ap._format_master_cv(user)
    assert cc.fact_sheet(user, e2e.JOB) and latex.personalize_boilerplate(user)


async def test_an_unreadable_answer_is_not_shown_to_the_user(read_cv):
    with pytest.raises(ValueError) as e:
        await read_cv('{"name": "Riley SECRET", "skills": [')
    assert "SECRET" not in str(e.value) and "JSON" not in str(e.value)


async def test_start_up_repairs_cvs_saved_with_null_lists(real_app):
    main, db, _ = real_app
    broken = {**ANSWER, "experience": [{**ANSWER["experience"][0], "bullets": None}]}
    await db.users.insert_many(
        [
            {"email": "a@example.com", "cv": {"structured": broken, "filename": "a"}},
            {"email": "b@example.com"},
        ]
    )
    async with main.app.router.lifespan_context(main.app):
        cv = (await db.users.find_one({"email": "a@example.com"}))["cv"]
    assert cv["structured"]["experience"][0]["bullets"] == []
    assert cv["filename"] == "a" and cv["structured"]["name"] == "Riley Tester"


# ── P19: small tasks that may not add facts ────────────────────────────────

NOTE = "i know abit of kubernetes"


@pytest.fixture
def tidy(monkeypatch):
    async def run(raw, answer, record=None):
        class Model:
            async def ainvoke(self, messages):
                return SimpleNamespace(content=answer)

        async def env(*a, **k):
            return Model()

        async def nothing(*a, **k):
            if record:
                raise record

        monkeypatch.setattr(text_cleanup, "env_llm", env)
        monkeypatch.setattr(text_cleanup, "record_from_llm_response", nothing)
        return await text_cleanup.clean_candidate_text(raw, "about me", user_id="u1")

    return run


@pytest.mark.parametrize(
    "answer",
    [
        "I have 12 years of Kubernetes and led 40 people.",
        "I have twelve years of Kubernetes.",
        "I know a bit of Kubernetes from my work at Google.",
        "I know a bit of Kubernetes and PostgreSQL.",
        "",
        None,
        [],
    ],
)
async def test_a_tidied_note_with_something_new_is_refused(tidy, answer):
    assert await tidy(NOTE, answer) == NOTE


@pytest.mark.parametrize(
    "raw, answer",
    [
        (NOTE, "I know a bit of Kubernetes."),
        (NOTE, [{"type": "text", "text": "I know a bit of Kubernetes."}]),
        ("i use pyhton n fast api for 3 yrs", "I have used Python and FastAPI for 3 years."),
        ("two yrs at acme, dublin", "I spent two years at Acme, Dublin."),
        ("used node js", "I used Node.js."),
        ("three years java", "I have 3 years of Java."),
    ],
)  # fmt: skip
async def test_a_plain_tidy_up_is_used(tidy, raw, answer):
    want = answer if isinstance(answer, str) else answer[0]["text"]
    assert await tidy(raw, answer) == want


async def test_a_note_is_saved_when_the_usage_log_fails(tidy):
    got = await tidy(NOTE, "I know a bit of Kubernetes.", RuntimeError("db"))
    assert got in (NOTE, "I know a bit of Kubernetes.")


COOK = "Cook wanted for a busy kitchen in Cork. Call The Blue Door to apply."


@pytest.mark.parametrize(
    "answer, want",
    [
        ({"title": "Chief Wizard", "company": "Google", "location": "Dublin"}, ("", "", "")),
        ({"title": "Cook", "company": "The Blue Door", "location": "Cork, Ireland"}, ("Cook", "The Blue Door", "Cork")),
        ({"title": "Cook", "company": None, "location": ["Cork"]}, ("Cook", "", "Cork")),
    ],
)  # fmt: skip
@pytest.mark.parametrize("blocks", [False, True])
async def test_a_job_title_must_be_in_the_post(monkeypatch, answer, want, blocks):
    text = json.dumps(answer)
    content = [{"type": "text", "text": text}] if blocks else text

    class Model:
        async def ainvoke(self, messages):
            return SimpleNamespace(content=content)

    async def env(*a, **k):
        return Model()

    async def nothing(*a, **k):
        return None

    monkeypatch.setattr(jd_extract, "env_llm", env)
    monkeypatch.setattr(jd_extract, "record_from_llm_response", nothing)
    got = await jd_extract.llm_title_company(COOK, "u1")
    assert (got["title"], got["company"], got["location"]) == want


# ── P20: sections without a field of their own ─────────────────────────────

MORE = (
    CV_TEXT
    + """
Publications
Graphs at scale, VLDB 2023
Awards
Best Newcomer, Cork Tech 2022
Memberships
Member of Engineers Ireland
Volunteer
Helper, Red Cross
"""
)
OTHER = [
    {"title": "Publications", "items": ["Graphs at scale, VLDB 2023"]},
    {"title": "Awards", "items": ["Best Newcomer, Cork Tech 2022"]},
]


async def test_each_extra_section_is_stored_or_named_in_a_warning(read_cv):
    cv = await read_cv(json.dumps({**ANSWER, "other_sections": OTHER}), MORE)
    assert cv["other_sections"] == OTHER
    told = "\n".join(cv["parse_warnings"])
    assert "Memberships" in told and "volunteer" in told
    assert "Publications" not in told and "Awards" not in told


async def test_an_award_read_into_another_section_gives_no_warning(read_cv):
    job = {
        **ANSWER["experience"][0],
        "bullets": ["Best Newcomer, Cork Tech 2022", "Member of Engineers Ireland"],
    }
    cv = await read_cv(
        json.dumps({**ANSWER, "experience": [job], "other_sections": OTHER[:1]}), MORE
    )
    told = "\n".join(cv["parse_warnings"])
    assert "Awards" not in told and "Memberships" not in told


async def test_extra_sections_reach_scores_packs_and_the_pdf(mongo_db, monkeypatch):
    from tests import redteam_fake as rt

    rt.install(monkeypatch)
    cv = {**e2e.CV, "other_sections": OTHER}
    user = {"_id": "u", "cv": {"structured": cv}}
    await rating.rate_job_for_user(e2e.JOB, user)
    wanted = ("Graphs at scale, VLDB 2023", "Best Newcomer")
    for text in (
        PROMPTS[-1][1],
        ap._format_master_cv(user),
        ap.cv_proof(user),
        ap._cv_context(user),
        "\n".join(cc.fact_sheet(user, e2e.JOB).values()),
        await rating.generate_job_brief(e2e.JOB, user, {"score": 7}),
        latex.personalize_boilerplate(user),
    ):
        assert all(w in text for w in wanted)
    hidden = {**user, "cv_sections": {"other_sections": False}}
    assert "Best Newcomer" not in latex.personalize_boilerplate(hidden)


def test_an_own_template_without_a_place_for_them_is_pointed_out():
    own = latex.CV_LATEX_BOILERPLATE.replace("{{{GEOMETRY}}}", "").replace(
        "{{{TITLE_SPACING}}}", ""
    )
    own = own.replace(
        "{{{BODY_SECTIONS}}}", "{{{SUMMARY_PLACEHOLDER}}}{{{EXPERIENCE_PLACEHOLDER}}}"
    )
    user = {
        "cv": {"structured": {**e2e.CV, "other_sections": OTHER}},
        "cv_latex_template": own,
    }
    assert latex.custom_template_error(user) is None
    assert latex._extras_left_out(user)


@pytest.mark.parametrize("text, said", [(GERMAN_JD, True), (e2e.JD, False)])
async def test_the_job_page_knows_a_post_is_not_in_english(client, text, said):
    c, db, user = client
    job = await db.jobs.insert_one(
        {"crawled_by": str(user["_id"]), "title": "Dev", "full_text": text}
    )
    body = (await c.get(f"/jobs/{job.inserted_id}")).json()
    assert body["not_english"] is said


async def test_a_cv_in_another_language_says_so_on_upload(read_cv):
    text = "\n".join(
        [GERMAN_CV["summary"], "Acme", *GERMAN_CV["experience"][0]["bullets"]]
    )
    cv = await read_cv(json.dumps(GERMAN_CV), text)
    assert "not in English" in cv["parse_warnings"][0]
    assert "parse_warnings" not in await read_cv(json.dumps(ANSWER))
