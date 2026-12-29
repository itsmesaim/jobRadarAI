"""Template picker backend: catalog, selection, and the preview image of the user's own CV."""

import re

import httpx
import pytest
from tests.conftest import needs_tectonic
from fastapi import FastAPI

from core import rate_limit
from deps import get_current_user
from routes import users as users_routes
from services import cv_preview
from services.apply_pack_backstops import find_source_issues

OWN_CV = {
    "name": "Riley Quinn",
    "email": "riley@example.com",
    "summary": "Backend developer.",
    "experience": [
        {
            "title": "Dev",
            "company": "Fictional Labs",
            "start": "2021",
            "end": "Present",
            "bullets": ["Built billing", "Wrote tests"],
        }
    ],
    "skills": [{"category": "Backend", "items": ["Python"]}],
    "projects": [],
    "education": [],
}
USER = {
    "_id": "u1",
    "name": "Riley Quinn",
    "cv": {"structured": OWN_CV},
    "cv_template_preset": "classic",
}


def test_catalog_offers_three_ats_safe_templates_and_a_custom_option_is_separate():
    ids = [t["id"] for t in cv_preview.TEMPLATES]
    assert ids == ["slate", "classic", "compact"]
    assert all(t["blurb"] and t["font"] for t in cv_preview.TEMPLATES)
    assert "custom" not in cv_preview.BUILT_IN_IDS


def test_preview_renders_the_users_own_cv_in_the_chosen_style():
    u, sample = cv_preview.preview_user(USER, "compact")
    assert (
        sample is False
        and u["cv"]["structured"]["name"] == "Riley Quinn"
        and u["cv_template_preset"] == "compact"
    )


def test_a_saved_custom_template_never_hides_a_built_in_preview():
    u, _ = cv_preview.preview_user({**USER, "cv_latex_template": GOOD_TEX}, "slate")
    assert u["cv_latex_template"] == ""
    custom, _ = cv_preview.preview_user(
        {**USER, "cv_latex_template": GOOD_TEX}, "custom"
    )
    assert custom["cv_latex_template"]


def test_no_cv_means_made_up_sample_data_and_bad_presets_are_refused():
    u, sample = cv_preview.preview_user({"_id": "u2", "name": "New User"}, "slate")
    assert sample is True and u["cv"]["structured"]["name"] == "Alex Sample"
    with pytest.raises(ValueError):
        cv_preview.preview_user(USER, "nope")
    with pytest.raises(ValueError):
        cv_preview.preview_user(USER, "custom")  # none saved


def test_the_sample_cv_and_every_template_compile_to_clean_source():
    from services import cv_latex_boilerplate as bp

    for t in cv_preview.BUILT_IN_IDS:
        u, _ = cv_preview.preview_user({"_id": "x"}, t)
        assert find_source_issues(bp.personalize_boilerplate(u)) == []


@needs_tectonic
def test_render_gives_a_png_and_styles_differ_and_repeat_calls_use_the_cache():
    a, _ = cv_preview.render_preview(USER, "slate")
    b, _ = cv_preview.render_preview(USER, "classic")
    assert a[:8] == b"\x89PNG\r\n\x1a\n" and b[:8] == a[:8] and a != b and len(a) > 5000
    before = len(cv_preview._CACHE)
    again, _ = cv_preview.render_preview(USER, "slate")
    assert again is a and len(cv_preview._CACHE) == before


@pytest.fixture
async def client():
    rate_limit._hits.clear()
    app = FastAPI()
    app.include_router(users_routes.router)
    state = {"user": USER}

    async def current():
        return state["user"]

    app.dependency_overrides[get_current_user] = current
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        yield c, state


@pytest.mark.anyio
@needs_tectonic
async def test_routes_list_templates_and_return_a_preview_png(client):
    c, state = client
    r = await c.get("/users/cv-templates")
    j = r.json()
    assert r.status_code == 200 and [t["id"] for t in j["templates"]] == [
        "slate",
        "classic",
        "compact",
    ]
    assert (
        j["selected"] == "classic" and j["has_custom"] is False and j["has_cv"] is True
    )
    p = await c.get("/users/cv-preview", params={"preset": "slate"})
    assert (
        p.status_code == 200
        and p.headers["content-type"] == "image/png"
        and p.headers["x-preview-sample"] == "false"
    )
    assert p.content[:4] == b"\x89PNG"
    assert (
        await c.get("/users/cv-preview", params={"preset": "bogus"})
    ).status_code == 400
    assert (
        await c.get("/users/cv-preview", params={"preset": "custom"})
    ).status_code == 400
    state["user"] = {"_id": "u3", "name": "New"}
    s = await c.get("/users/cv-preview", params={"preset": "slate"})
    assert s.headers["x-preview-sample"] == "true"


@pytest.mark.anyio
@needs_tectonic
async def test_preview_is_rate_limited(client):
    c, _ = client
    codes = [
        (await c.get("/users/cv-preview", params={"preset": "slate"})).status_code
        for _ in range(32)
    ]
    assert codes[0] == 200 and 429 in codes


# ── security ──────────────────────────────────────────────────────────────────────────
from bson import ObjectId  # noqa: E402

OTHER_CV = {
    **OWN_CV,
    "name": "Morgan Other",
    "email": "morgan@example.com",
    "summary": "Data analyst.",
}


@pytest.mark.anyio
async def test_login_is_required():
    app = FastAPI()
    app.include_router(
        users_routes.router
    )  # no dependency override: the real auth runs
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        for path in ("/users/cv-preview?preset=slate", "/users/cv-templates"):
            assert (await c.get(path)).status_code in (401, 403)
            assert (
                await c.get(path, headers={"Authorization": "Bearer junk"})
            ).status_code == 401


@needs_tectonic
def test_the_cache_never_hands_one_user_another_users_image(monkeypatch):
    calls = []
    real = cv_preview.compile_tex_to_pdf
    monkeypatch.setattr(
        cv_preview, "compile_tex_to_pdf", lambda tex: (calls.append(tex), real(tex))[1]
    )
    cv_preview._CACHE.clear()
    a = {"_id": "user-a", "cv": {"structured": OWN_CV}}
    b = {"_id": "user-b", "cv": {"structured": OWN_CV}}  # even identical content
    cv_preview.render_preview(a, "slate")
    cv_preview.render_preview(b, "slate")
    assert len(calls) == 2  # B did not read A's cache entry
    assert all(k for k in cv_preview._CACHE) and len(cv_preview._CACHE) == 2
    cv_preview.render_preview(a, "slate")
    assert len(calls) == 2  # A's own repeat is cached


@pytest.mark.anyio
@needs_tectonic
async def test_second_user_gets_their_own_cv_never_the_first_users():
    rate_limit._hits.clear()
    cv_preview._CACHE.clear()
    state = {"user": {"_id": ObjectId(), "cv": {"structured": OWN_CV}}}
    app = FastAPI()
    app.include_router(users_routes.router)

    async def current():
        return state["user"]

    app.dependency_overrides[get_current_user] = current
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        first = (await c.get("/users/cv-preview", params={"preset": "slate"})).content
        state["user"] = {"_id": ObjectId(), "cv": {"structured": OTHER_CV}}
        second = await c.get("/users/cv-preview", params={"preset": "slate"})
    assert second.status_code == 200 and second.content != first
    # B's own source holds B's name and none of A's
    from services import cv_latex_boilerplate as bp

    u, _ = cv_preview.preview_user(state["user"], "slate")
    tex = bp.personalize_boilerplate(u)
    assert "Morgan Other" in tex and "Riley Quinn" not in tex


@pytest.mark.anyio
@needs_tectonic
async def test_rate_limit_is_per_user_not_per_address():
    rate_limit._hits.clear()
    state = {"user": {"_id": ObjectId(), "cv": {"structured": OWN_CV}}}
    app = FastAPI()
    app.include_router(users_routes.router)

    async def current():
        return state["user"]

    app.dependency_overrides[get_current_user] = current
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        for _ in range(30):
            await c.get("/users/cv-preview", params={"preset": "slate"})
        assert (
            await c.get("/users/cv-preview", params={"preset": "slate"})
        ).status_code == 429
        state["user"] = {
            "_id": ObjectId(),
            "cv": {"structured": OWN_CV},
        }  # same address, new user
        assert (
            await c.get("/users/cv-preview", params={"preset": "slate"})
        ).status_code == 200


@pytest.mark.anyio
@pytest.mark.parametrize(
    "bad",
    [
        "../../etc/passwd",
        "slate/../../x",
        "\\input{/etc/passwd}",
        "slate%00",
        "/etc/passwd",
        "SLATE ",
        "technical;ls",
        "",
        "custom/../x",
        "a" * 5000,
    ],
)
@needs_tectonic
async def test_preset_is_whitelisted_and_cannot_reach_paths_or_latex(client, bad):
    c, _ = client
    r = await c.get("/users/cv-preview", params={"preset": bad})
    assert r.status_code in (400, 200)
    if r.status_code == 200:  # only "SLATE " (trimmed, lower-cased) is a real preset
        assert bad.strip().lower() in cv_preview.BUILT_IN_IDS
    else:
        assert "etc/passwd" not in r.text


def test_a_preset_string_never_reaches_the_latex_source():
    u, _ = cv_preview.preview_user(USER, "classic")
    from services import cv_latex_boilerplate as bp

    assert (
        "classic"
        not in bp.personalize_boilerplate(u).lower().split("\\begin{document}")[1]
    )
    for bad in ("\\input{x}", "../x", "slate\n"):
        with pytest.raises(ValueError):
            cv_preview.preview_user(USER, bad)


# ── custom template preview uses the same guards as upload and build ───────────────────
from services.latex_template_safe import sanitize_and_validate_latex  # noqa: E402

GOOD_TEX = (
    "\\documentclass{article}\\begin{document}NAME_PLACEHOLDER\n{{{SUMMARY_PLACEHOLDER}}}\n"
    "{{{EXPERIENCE_PLACEHOLDER}}}\\end{document}"
)
HOSTILE = {
    "input": "\\input{/etc/hostname}",
    "input_relative": "\\input{secrets}",
    "openin": "\\openin5=/etc/passwd",
    "write18": "\\immediate\\write18{id}",
    "write18_plain": "\\write18{id}",
    "outside_path": "\\usepackage{../../../etc/x}",
    "abs_path_brace": "\\usepackage{/etc/x}",
    "include": "\\include{/etc/hostname}",
    "readfile": "\\read5 to \\x",
    "obfuscated": "\\cs^^6eame input\\endcsname{/etc/hostname}",
}


@pytest.mark.parametrize("name,evil", list(HOSTILE.items()))
def test_preview_refuses_a_saved_template_with_a_file_or_shell_escape(name, evil):
    tex = GOOD_TEX.replace("NAME_PLACEHOLDER", "NAME_PLACEHOLDER " + evil)
    with pytest.raises(ValueError):
        sanitize_and_validate_latex(tex)  # upload path
    with pytest.raises(ValueError):
        cv_preview.preview_user(
            {**USER, "cv_latex_template": tex}, "custom"
        )  # preview path
    # even a template stored before a validator fix never reaches the compiler
    from services import cv_latex_boilerplate as bp

    built = bp.personalize_boilerplate({**USER, "cv_latex_template": tex})
    assert evil not in built and "/etc/hostname" not in built


@pytest.mark.anyio
async def test_the_route_answers_400_for_a_hostile_saved_template_and_never_compiles(
    monkeypatch,
):
    rate_limit._hits.clear()
    compiled = []
    monkeypatch.setattr(
        cv_preview, "compile_tex_to_pdf", lambda tex: compiled.append(tex)
    )
    user = {
        **USER,
        "cv_latex_template": GOOD_TEX.replace(
            "NAME_PLACEHOLDER", "NAME_PLACEHOLDER \\input{/etc/hostname}"
        ),
    }
    app = FastAPI()
    app.include_router(users_routes.router)

    async def current():
        return user

    app.dependency_overrides[get_current_user] = current
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        r = await c.get("/users/cv-preview", params={"preset": "custom"})
    assert r.status_code == 400 and "cannot be previewed" in r.text and compiled == []


@needs_tectonic
def test_a_clean_saved_template_previews_and_the_compiler_runs_without_shell_escape(
    monkeypatch,
):
    from services import pdf_compile

    ran, run = [], pdf_compile.subprocess.run

    def record(cmd, **kwargs):
        ran.append(cmd)
        return run(cmd, **kwargs)

    monkeypatch.setattr(pdf_compile.subprocess, "run", record)
    png, sample = cv_preview.render_preview(
        {**USER, "cv_latex_template": GOOD_TEX}, "custom"
    )
    assert png[:4] == b"\x89PNG" and sample is False
    (cmd,) = [c for c in ran if "doc.tex" in c]
    assert "--unshare-all" in cmd and cmd[-2:] == ["/opt/tectonic/tectonic", "doc.tex"]
    assert not {"-Z", "--shell", "-shell", "--untrusted"} & set(cmd)
