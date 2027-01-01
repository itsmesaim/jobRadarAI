# ruff: noqa: F811  (pytest fixtures imported from other test files)
"""The review of batch M4: long posts, short skill names, no CV data lost, languages."""

import json
from types import SimpleNamespace

import pytest
from bson import ObjectId

from services import apply_pack as ap
from services import claim_check, cv_parser, jd_extract, job_chat, rating, url_fetch
from services import cv_latex_boilerplate as latex
from services.bullet_review import enforce, review
from services.cv_parser import flatten_skills, repair_saved_cvs, tidy_cv
from services.jd_text import fit_jd
from services.keyword_coverage import clean_skill, skill_in_text, term_in_text
from services.language import looks_english
from tests import redteam_fake as rt
from tests import test_pack_end_to_end as e2e
from tests.conftest import FakeChatLLM, needs_tectonic
from tests.test_m3_cv_packs import run_pack  # noqa: F401
from tests.test_m4_reading_language import ANSWER, CV_TEXT, read_cv  # noqa: F401
from tests.test_refunds import client  # noqa: F401

pytestmark = pytest.mark.anyio

# ── 1: the whole post, up to 20,000 characters ─────────────────────────────


def post(length: int) -> str:
    """A post without headings, every line its own text."""
    return "".join(f"Line {n} asks for one more thing.\n" for n in range(length))[
        :length
    ]


def test_a_post_of_20000_characters_is_sent_whole():
    assert fit_jd(post(20_000)) == post(20_000)


@pytest.mark.parametrize("length", [20_001, 26_000, 90_000])
def test_a_longer_post_keeps_all_that_was_sent_before_and_its_end(length):
    text = post(length)
    out = fit_jd(text)
    assert out.startswith(text[:12_000]) and out.endswith(text[-7_000:])
    assert len(out) <= 20_000 and "left out" in out


async def test_every_ai_step_gets_the_whole_post(mongo_db, monkeypatch, run_pack):
    text = post(19_000) + "LASTLINE"
    job = {**e2e.JOB, "full_text": text}
    user = {"_id": ObjectId(), "cv": {"structured": e2e.CV}}
    seen = []

    class Model(FakeChatLLM):
        def with_structured_output(self, *a, **k):
            return self

        async def ainvoke(self, messages, **k):
            seen.append("\n".join(m.content for m in messages))
            raise RuntimeError("enough")

    async def pick(*a, **k):
        return SimpleNamespace(llm=Model(""), provider="openai", model="fake")

    async def env(*a, **k):
        return Model("")

    monkeypatch.setattr(job_chat, "pick_llm", pick)
    monkeypatch.setattr(rating, "env_llm", env)
    monkeypatch.setattr(jd_extract, "env_llm", env)
    await rating.roast_job_fit(job, user)
    await jd_extract.llm_title_company(text, "u1")
    try:
        await job_chat.reply_to_job_chat(
            job=job, user=user, rating={"score": 8}, message="How many years do I have?"
        )
    except RuntimeError:
        pass
    assert len(seen) >= 3
    seen.append(await rating.generate_job_brief(job, user, {"score": 7}))
    seen.append("\n".join(claim_check.fact_sheet(user, job).values()))
    await run_pack("cover", job={"full_text": text})
    seen += [human for _, human in rt.PROMPTS if "Line 5 " in human]
    assert len(seen) > 9  # the steps of the pack too
    for prompt in seen:
        assert "LASTLINE" in prompt and "Line 300 " in prompt


async def test_a_linked_page_is_kept_up_to_the_same_length():
    title, text = url_fetch.page_text(f"<p>{'a' * 19_000} LASTLINE</p>")
    assert text.endswith("LASTLINE")


# ── 2: short skill names in lower case ─────────────────────────────────────


@pytest.mark.parametrize(
    "skill, text",
    [
        ("Go", "3 years of go experience"),
        ("Go", "I use python and go daily"),
        ("Go", "python go sql docker"),
        ("REST", "rest and graphql apis"),
        ("R", "python and r"),
        ("R", "knowledge of r or python"),
        ("C", "embedded c developer"),
        # a capital Go is always the language
        ("Go", "Used Go to build APIs"),
        ("Go", "Chose Go to replace Java"),
        ("Go", "Go through gRPC"),
        ("Go", "Migrated Java services to Go to cut cost"),
        ("Go", "GO"),
    ],
)
def test_a_real_skill_counts(skill, text):
    assert skill_in_text(skill, text) and term_in_text(skill, text)
    assert clean_skill(skill, text)


@pytest.mark.parametrize(
    "skill, text",
    [
        ("Go", "I go to meetings"),
        ("Go", "go to meetings"),
        ("Go", "led go-live and go to market work"),
        ("REST", "trained the rest of the team"),
        ("REST", "the rest of the team"),
    ],
)
def test_the_ordinary_word_does_not(skill, text):
    assert not skill_in_text(skill, text) and not term_in_text(skill, text)


def test_a_must_have_written_in_lower_case_does_not_cap_the_score():
    line = "Must have strong Go experience"
    job = {"title": "Backend Engineer"}
    assert not rating._missing_name(line, line, line, job, "3 years of go experience")
    assert rating._missing_name(line, line, line, job, "I go to meetings")


# ── 3: nothing in a CV is dropped ──────────────────────────────────────────

ODD = {
    "project text": ({"projects": ["Parcel tracker in Golang"]}, "Parcel tracker"),
    "projects as one text": ({"projects": "Parcel tracker"}, "Parcel tracker"),
    "projects by name": ({"projects": {"Parcel": {"tech": ["Go"]}}}, "Parcel"),
    "education text": ({"education": ["BSc Physics, UCD 2020"]}, "BSc Physics, UCD"),
    "education as one text": ({"education": "BSc Physics, UCD"}, "BSc Physics, UCD"),
    "experience text": ({"experience": ["Baker at Breadly\nBaked rye"]}, "Baked rye"),
    "experience by employer": (
        {"experience": {"Breadly": {"title": "Baker", "bullets": ["Baked rye"]}}},
        "Breadly",
    ),
    "experience lists by employer": ({"experience": {"Breadly": ["Baked"]}}, "Breadly"),
    "experience in lists": ({"experience": [["Baker", "Baked rye"]]}, "Baked rye"),
    "skills under other names": (
        {"skills": [{"name": "Ovens", "skills": ["Kneading"]}]},
        "Kneading",
    ),
    "skills as records": ({"skills": [{"name": "Kneading", "level": "x"}]}, "Kneading"),
    "certificates by name": ({"certifications": {"aws": "CKA"}}, "aws: CKA"),
    "languages by name": ({"languages": [{"Irish": "fluent"}]}, "Irish: fluent"),
}


@pytest.mark.parametrize("odd, said", ODD.values(), ids=ODD)
def test_odd_shapes_are_kept_and_usable(odd, said):
    cv = tidy_cv({**ANSWER, "summary": "Engineer.", **odd})
    assert tidy_cv(cv) == cv
    user = {"cv": {"structured": cv}}
    pages = [ap._format_master_cv(user), latex.personalize_boilerplate(user)]
    if "skills" not in odd:  # the fact sheet has no skills list, for any CV
        pages.append("\n".join(claim_check.fact_sheet(user, e2e.JOB).values()))
    for page in pages:
        assert said in page, page
        assert "None" not in page


def test_an_odd_education_prints_no_made_up_words():
    cv = tidy_cv({**ANSWER, "education": ["BSc Physics, UCD 2020"]})
    tex = latex.personalize_boilerplate({"cv": {"structured": cv}})
    assert "BSc Physics, UCD 2020" in tex and "Institution" not in tex


NAMED = {
    "project": {"projects": {"Alpha": {"name": "Parcel"}}},
    "project, all fields": {
        "projects": {"Alpha": {"name": "Parcel", "description": "Tracks"}}
    },
    "school": {"education": {"Trinity": {"degree": "BSc"}}},
    "school with text": {"education": {"Trinity": "BSc"}},
    "job title": {"experience": {"Baker": {"company": "Breadly"}}},
    "skill groups in a list": {"skills": [{"Ovens": ["Gas"]}, {"Tools": ["Peel"]}]},
    "two skill groups in one": {"skills": [{"Ovens": ["Gas"], "Tools": ["Peel"]}]},
    "language": {"languages": [{"irish": "fluent"}]},
    "certificate": {"certifications": {"aws": {"year": "2021"}}},
    "award section": {"other_sections": [{"Prizes": ["Gold loaf"]}]},
    "award section, named": {"other_sections": [{"name": "Prizes", "items": ["Gold"]}]},
}


@pytest.mark.parametrize("odd", NAMED.values(), ids=NAMED)
async def test_a_name_used_as_a_key_is_kept(odd, mongo_db):
    names = {"Alpha", "Parcel", "Tracks", "Trinity", "BSc", "Baker", "Breadly", "Ovens"}
    names |= {"Gas", "Tools", "Peel", "irish", "fluent", "aws", "2021", "Prizes"}
    names = {n for n in names | {"Gold"} if n in json.dumps(odd)}
    shown = ap._format_master_cv({"cv": {"structured": tidy_cv({**ANSWER, **odd})}})
    assert not {n for n in names if n not in shown}
    await mongo_db.users.insert_one({"cv": {"structured": {**ANSWER, **odd}}})
    await repair_saved_cvs(mongo_db)
    cv = (await mongo_db.users.find_one({}))["cv"]["structured"]
    assert not {n for n in names if n not in json.dumps(cv)}


def test_a_key_that_repeats_the_name_is_not_added_again():
    cv = tidy_cv({**ANSWER, "projects": {"Parcel": {"name": "Parcel", "tech": ["Go"]}}})
    assert cv["projects"] == [{"name": "Parcel", "tech": ["Go"], "bullets": []}]


async def test_repair_leaves_a_section_it_is_not_sure_of(mongo_db):
    saved = {**ANSWER, "languages": [{"level": "B2"}], "projects": None}
    await mongo_db.users.insert_one({"cv": {"structured": saved}})
    await repair_saved_cvs(mongo_db)
    cv = (await mongo_db.users.find_one({}))["cv"]["structured"]
    assert cv["languages"] == [{"level": "B2"}]  # "level" would be lost
    assert cv["projects"] == []


@pytest.mark.parametrize(
    "links",
    [
        {"github": ["https://github.com/x", "https://github.com/y"]},
        {
            "github": {"url": "https://github.com/x"},
            "website": ["https://github.com/y"],
        },
        ["https://github.com/x", "https://github.com/y"],
        "https://github.com/x https://github.com/y",
    ],
    ids=["list inside", "record inside", "list", "text"],
)
async def test_odd_links_open_settings_and_the_pdf(client, links):
    from routes.users import router

    c, db, user = client
    c._transport.app.include_router(router)
    await db.users.update_one(
        {"_id": user["_id"]}, {"$set": {"cv.structured": {**ANSWER, "links": links}}}
    )
    r = await c.get("/users/preferences")
    assert r.status_code == 200 and "github.com/x" in r.json()["link_github"]
    saved = await db.users.find_one({"_id": user["_id"]})
    assert "github.com/x" in latex.personalize_boilerplate(saved)
    assert "github.com/y" in json.dumps(tidy_cv({**ANSWER, "links": links})["links"])


@pytest.mark.parametrize(
    "links",
    [
        ["https://github.com/x", "linkedin.com/in/x", "https://x.dev", "https://y.dev"],
        "https://github.com/x, linkedin.com/in/x https://x.dev https://y.dev",
        [
            {"label": "GitHub", "url": "https://github.com/x"},
            "linkedin.com/in/x",
            "https://x.dev",
            "https://y.dev",
        ],
    ],
    ids=["list", "text", "records"],
)
def test_links_in_a_list_or_text_are_kept(links):
    cv = tidy_cv({**ANSWER, "links": links})
    got = latex.cv_links({"cv": {"structured": cv}})
    assert "github.com/x" in got["github"] and "linkedin.com/in/x" in got["linkedin"]
    assert "x.dev" in got["website"] and "y.dev" in json.dumps(cv["links"])


async def test_start_up_repair_deletes_nothing(mongo_db):
    saved = {
        **ANSWER,
        "projects": ["Parcel tracker"],
        "links": ["https://github.com/x"],
        "skills": [{"name": "Ovens", "skills": ["Kneading"]}],
    }
    await mongo_db.users.insert_one({"cv": {"structured": saved}})
    assert await repair_saved_cvs(mongo_db) == 1
    cv = (await mongo_db.users.find_one({}))["cv"]["structured"]
    for text in ("Parcel tracker", "github.com/x", "Ovens", "Kneading", "Riley Tester"):
        assert text in json.dumps(cv)
    assert await repair_saved_cvs(mongo_db) == 0


async def test_start_up_repair_leaves_a_cv_it_would_cut(mongo_db, monkeypatch):
    saved = {**ANSWER, "projects": ["Parcel tracker"]}
    await mongo_db.users.insert_one({"cv": {"structured": saved}})
    monkeypatch.setattr(cv_parser, "tidy_cv", lambda cv: {**cv, "projects": []})
    assert await repair_saved_cvs(mongo_db) == 0
    assert (await mongo_db.users.find_one({}))["cv"]["structured"] == saved


async def test_a_cv_read_into_plain_text_is_kept_with_a_warning(read_cv):
    cv = await read_cv(
        json.dumps({**ANSWER, "education": ["BSc Physics, UCD 2020"]}),
        CV_TEXT + "BSc Physics, UCD 2020\n",
    )
    assert "BSc Physics, UCD 2020" in json.dumps(cv["education"])
    assert any("education" in w for w in cv["parse_warnings"])


FULL_TEXT = CV_TEXT + (
    "Education\nBSc Physics, University College Dublin, 2016 - 2020\n"
    "Projects\nParcel tracker, follows parcels across Ireland for small shops\n"
)
FULL = {
    **ANSWER,
    "education": [
        {
            "degree": "BSc Physics",
            "institution": "University College Dublin",
            "start": "2016",
            "end": "2020",
        }
    ],
    "projects": [
        {
            "name": "Parcel tracker",
            "description": "follows parcels across Ireland for small shops",
            "tech": [],
            "bullets": [],
        }
    ],
}


@pytest.fixture
def upload(client, monkeypatch):
    c, db, user = client

    async def run(answer, text=FULL_TEXT, old=FULL):
        class Model:
            async def ainvoke(self, messages):
                content = answer if isinstance(answer, str) else json.dumps(answer)
                return SimpleNamespace(content=content)

        async def pick(*a, **k):
            return SimpleNamespace(llm=Model(), provider="fake", model="fake")

        monkeypatch.setattr(cv_parser, "pick_llm", pick)
        await db.users.update_one(
            {"_id": user["_id"]},
            {"$set": {"cv": {"structured": old, "filename": "old.txt"}}},
        )
        r = await c.post("/cv/upload", files={"file": ("new.txt", text.encode())})
        return r, (await db.users.find_one({"_id": user["_id"]}))["cv"]

    return run


async def test_a_reading_without_any_entries_does_not_replace_a_good_cv(upload):
    r, cv = await upload({**ANSWER, "experience": [], "skills": ["Python"]})
    assert r.status_code == 422 and "was not changed" in r.json()["detail"]
    assert cv["structured"] == FULL and cv["filename"] == "old.txt"


def told(response) -> str:
    assert response.status_code == 201, response.text
    return "\n".join(response.json()["structured"].get("parse_warnings", []))


@pytest.mark.parametrize(
    "answer, named",
    [
        ({**FULL, "education": []}, "BSc Physics"),
        ({**FULL, "projects": []}, "Parcel tracker"),
        ({**FULL, "experience": []}, "Acme"),
    ],
    ids=["education", "projects", "experience"],
)
async def test_a_missing_section_is_saved_and_named(upload, answer, named):
    r, cv = await upload(answer)
    assert named in told(r) and cv["filename"] == "new.txt"


def job(n: int) -> dict:
    return {
        "title": "Engineer",
        "company": f"Firm{n}",
        "start": f"{2010 + n}",
        "end": f"{2011 + n}",
        "bullets": [f"Built alpha{n} and beta{n}"],
    }


FIVE = {**ANSWER, "experience": [job(n) for n in range(5)]}
FIVE_TEXT = "Riley Tester\nPython, FastAPI\n" + "\n".join(
    f"Engineer, {j['company']} {j['start']} - {j['end']}\n{j['bullets'][0]}"
    for j in FIVE["experience"]
)


@pytest.mark.parametrize("old", [FIVE, {}], ids=["an old cv", "a first cv"])
async def test_two_of_five_jobs_missing_are_named(upload, old):
    part = {**FIVE, "experience": FIVE["experience"][2:]}
    r, cv = await upload(part, text=FIVE_TEXT, old=old)
    assert "Firm0" in told(r) and "Firm1" in told(r) and "Firm2" not in told(r)
    assert len(cv["structured"]["experience"]) == 3
    r, _ = await upload(FIVE, text=FIVE_TEXT, old=old)
    assert told(r) == ""


@pytest.mark.parametrize("title", ["References", "Interests"])
async def test_a_small_section_left_out_does_not_block(upload, title):
    other = {"title": title, "items": ["Jane Doe, chess club"]}
    r, cv = await upload(
        FULL,
        text=f"{FULL_TEXT}\n{title}\nJane Doe, chess club\n",
        old={**FULL, "other_sections": [other]},
    )
    assert title in told(r) and cv["filename"] == "new.txt"


@pytest.mark.parametrize("old", [FULL, {}], ids=["an old cv", "a first cv"])
async def test_an_own_tex_cv_uploads_without_warnings(upload, old):
    tex = latex.personalize_boilerplate({"cv": {"structured": FULL}})
    r, cv = await upload(FULL, text=tex, old=old)
    assert told(r) == "" and cv["filename"] == "new.txt"


async def test_a_good_reading_and_a_shorter_cv_do_replace_it(upload):
    r, cv = await upload(FULL)
    assert r.status_code == 201 and cv["filename"] == "new.txt"
    # the new file itself no longer has the education and the project
    r, cv = await upload(ANSWER, text=CV_TEXT)
    assert r.status_code == 201 and cv["structured"]["education"] == []


async def test_a_first_cv_is_stored_also_when_a_part_is_missing(upload):
    r, cv = await upload({**FULL, "education": []}, old={})
    assert r.status_code == 201


@pytest.mark.parametrize("cut", [60, 150, 260, 420])
async def test_a_cut_off_answer_says_try_again(upload, cut):
    r, cv = await upload(json.dumps({"links": {"github": "g"}, **FULL})[:cut])
    assert r.status_code == 422 and "try again" in r.json()["detail"]
    assert cv["structured"] == FULL


# ── 4: languages, made-up awards, square brackets ──────────────────────────


def role(*bullets, company="Acme"):
    return ap.TailoredRole(
        company=company,
        bullets=[ap.TailoredBullet(text=b, has_real_metric=False) for b in bullets],
    )


GERMAN = {
    "summary": "Entwicklerin mit Erfahrung in der Betreuung von Kunden und Teams.",
    "experience": [
        {
            "company": "Acme",
            "bullets": ["Datenbankumzug geleitet", "Schnittstellen entwickelt"],
        },
        {
            "company": "Globex",
            "bullets": ["Berichte für die Kunden geschrieben und mit dem Team geprüft"],
        },
    ],
}


def test_english_bullets_of_a_short_german_job_stay():
    said = ["Led the database migration", "Developed interfaces"]
    kept, dropped = enforce([role(*said)], GERMAN)
    assert [b.text for b in kept[0].bullets] == said and not dropped
    assert not review([role(*said)], GERMAN, str(GERMAN), [])["summary"]["flagged"]


def test_a_short_german_job_in_an_english_cv_is_seen():
    cv = {
        "summary": "Developer with years of work for the clients and the team.",
        "experience": [
            {
                "company": "Acme",
                "bullets": ["Schnittstellen für Kunden entwickelt", "Umzug geleitet"],
            }
        ],
    }
    said = ["Developed interfaces for clients", "Led the move"]
    kept, dropped = enforce([role(*said)], cv)
    assert [b.text for b in kept[0].bullets] == said and not dropped


def test_requests_per_second_is_english():
    lines = [
        "Handled 5k requests per second",
        "Cut cost per order 20%",
        "3 releases per week",
    ]
    assert looks_english("\n".join(lines))
    assert looks_english("Built API for naïve café app at Zürich office")
    assert looks_english("github.com/a linkedin.com/in/b example.com")
    assert looks_english("Studied at MIT, worked at MIT Media Lab, MIT License")
    cv = {"experience": [{"company": "Acme", "bullets": lines}]}
    kept, dropped = enforce([role(lines[0], "Built a Kubernetes platform")], cv)
    assert dropped == ["Built a Kubernetes platform"]


async def test_an_award_that_is_not_in_the_cv_gets_a_warning(read_cv):
    text = CV_TEXT + "Awards\nBest Newcomer, Cork Tech 2022\n"
    other = [{"title": "Awards", "items": ["Best Newcomer, Cork Tech 2022", "Nobel Prize"]}]  # fmt: skip
    cv = await read_cv(json.dumps({**ANSWER, "other_sections": other}), text)
    told = "\n".join(cv["parse_warnings"])
    assert "Nobel Prize" in told and "Best Newcomer" not in told


@needs_tectonic
def test_square_brackets_print_in_the_line():
    import fitz

    from services.pdf_compile import compile_tex_to_pdf

    items = ["[Best Paper] Graphs", "Plain item", "*[2021] Star"]
    cv = {**e2e.CV, "other_sections": [{"title": "Awards", "items": items}]}
    user = {"cv": {"structured": cv}, "cv_template_preset": "compact"}
    pdf = compile_tex_to_pdf(latex.personalize_boilerplate(user))
    pages = fitz.open(stream=pdf[0], filetype="pdf")
    words = [w for p in pages for w in p.get_text("words")]
    left = {w[4]: w[0] for w in words}
    assert left["[Best"] == pytest.approx(left["Plain"], abs=1)
