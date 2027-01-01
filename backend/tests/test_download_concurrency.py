"""Download CV: double clicks, many roles at once, and the compile cap.

Compiles run through the real sandboxed tectonic where timing does not matter, and through a
slow stand-in where the test needs to count how many run at the same time.
"""

import asyncio
import threading
import time

import httpx
import pytest
from tests.conftest import needs_tectonic
from bson import ObjectId
from fastapi import FastAPI

from config import settings
from core import rate_limit
from deps import get_current_user
from routes import jobs as jobs_routes
from routes import users as users_routes
from services import pdf_compile
from services.pdf_compile import BUSY_MESSAGE, PdfBusyError
from tests.fixtures.pack_cases import backend_case


def _user():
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
    return {
        "_id": ObjectId(),
        "name": "Riley Quinn",
        "email": "riley@example.com",
        "cv": {"structured": st},
    }, c["content"]


class Counter:
    """Stands in for the real compile and records how many run at once."""

    def __init__(self, seconds=0.3):
        self.seconds, self.now, self.peak, self.lock = seconds, 0, 0, threading.Lock()
        self.calls = 0

    def __call__(self, tex, timeout_s=60):
        with self.lock:
            self.calls += 1
            self.now += 1
            self.peak = max(self.peak, self.now)
        time.sleep(self.seconds)
        with self.lock:
            self.now -= 1
        return REAL_PDF, 1


# The tectonic binary is not in git. Without it (a clean checkout, CI) the tests that really
# compile are skipped, and the ones that only count concurrency use this stand-in.
HAVE_ENGINE = pdf_compile.TECTONIC_BIN.exists()
REAL_PDF = (
    pdf_compile.compile_tex_to_pdf(
        "\\documentclass{article}\\begin{document}Riley Quinn riley@example.com Summary Skills\\end{document}"
    )[0]
    if HAVE_ENGINE
    else b"%PDF-1.4\n%stand-in\n"
)


def test_never_more_than_the_cap_compile_at_once_and_everyone_still_finishes(
    monkeypatch,
):
    c = Counter()
    monkeypatch.setattr(pdf_compile, "_compile", c)
    monkeypatch.setattr(pdf_compile, "_SLOTS", threading.BoundedSemaphore(3))
    done = []
    ts = [
        threading.Thread(
            target=lambda: done.append(pdf_compile.compile_tex_to_pdf("x")[1])
        )
        for _ in range(12)
    ]
    t0 = time.time()
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert c.peak == 3 and len(done) == 12
    assert time.time() - t0 >= 4 * 0.3 * 0.9  # 12 jobs in waves of 3


def test_when_every_slot_stays_taken_the_caller_gets_a_friendly_busy_error(monkeypatch):
    sem = threading.BoundedSemaphore(1)
    sem.acquire()
    monkeypatch.setattr(pdf_compile, "_SLOTS", sem)
    monkeypatch.setattr(settings, "latex_queue_wait_s", 0.2)
    with pytest.raises(PdfBusyError) as e:
        pdf_compile.compile_tex_to_pdf("x")
    assert str(e.value) == BUSY_MESSAGE


def test_a_failed_compile_always_gives_its_slot_back(monkeypatch):
    sem = threading.BoundedSemaphore(1)
    monkeypatch.setattr(pdf_compile, "_SLOTS", sem)
    monkeypatch.setattr(
        pdf_compile,
        "_compile",
        lambda *a, **k: (_ for _ in ()).throw(pdf_compile.PdfCompileError("boom")),
    )
    for _ in range(3):
        with pytest.raises(pdf_compile.PdfCompileError):
            pdf_compile.compile_tex_to_pdf("x")
    assert sem.acquire(timeout=0.1)  # still free


@pytest.fixture
async def app_client(monkeypatch):
    rate_limit._hits.clear()
    user, content = _user()
    app = FastAPI()
    app.include_router(jobs_routes.router)
    app.include_router(users_routes.router)

    async def current():
        return user

    async def cached(job_id, u):
        return {"_id": job_id, "title": "Backend Developer", "company": "Acme"}, content

    app.dependency_overrides[get_current_user] = current
    monkeypatch.setattr(jobs_routes, "_get_cached_apply_pack_content", cached)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test", timeout=60
    ) as c:
        yield c


@pytest.mark.anyio
async def test_clicking_download_cv_six_times_gives_six_good_pdfs_and_respects_the_cap(
    app_client, monkeypatch
):
    c = Counter(0.4)
    monkeypatch.setattr(pdf_compile, "_compile", c)
    monkeypatch.setattr(pdf_compile, "_SLOTS", threading.BoundedSemaphore(3))
    rs = await asyncio.gather(
        *[app_client.get("/jobs/abc/apply-pack/cv.pdf") for _ in range(6)]
    )
    assert [r.status_code for r in rs] == [200] * 6
    assert all(
        r.headers["content-type"] == "application/pdf" and r.content[:4] == b"%PDF"
        for r in rs
    )
    assert c.peak <= 3


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["cv", "cover-letter"])
async def test_six_identical_requests_compile_once(app_client, monkeypatch, kind):
    c = Counter(0.4)
    monkeypatch.setattr(pdf_compile, "_compile", c)
    monkeypatch.setattr(pdf_compile, "_SLOTS", threading.BoundedSemaphore(3))
    rs = await asyncio.gather(
        *[app_client.get(f"/jobs/abc/apply-pack/{kind}.pdf") for _ in range(6)]
    )
    assert [r.status_code for r in rs] == [200] * 6
    assert c.calls == 1
    await app_client.get(f"/jobs/abc/apply-pack/{kind}.pdf")  # next click builds again
    assert c.calls == 2


@pytest.mark.anyio
async def test_different_jobs_still_compile_separately(app_client, monkeypatch):
    c = Counter(0.2)
    monkeypatch.setattr(pdf_compile, "_compile", c)
    monkeypatch.setattr(pdf_compile, "_SLOTS", threading.BoundedSemaphore(3))
    rs = await asyncio.gather(
        app_client.get("/jobs/a/apply-pack/cv.pdf"),
        app_client.get("/jobs/b/apply-pack/cv.pdf"),
        app_client.get("/jobs/a/apply-pack/cover-letter.pdf"),
    )
    assert [r.status_code for r in rs] == [200] * 3 and c.calls == 3


@pytest.mark.anyio
async def test_failure_is_shared_then_retried(app_client, monkeypatch):
    calls = []

    def flaky(tex, timeout_s=60):
        calls.append(1)
        time.sleep(0.2)
        if len(calls) == 1:
            raise pdf_compile.PdfCompileError("boom")
        return REAL_PDF, 1

    monkeypatch.setattr(pdf_compile, "_compile", flaky)
    monkeypatch.setattr(pdf_compile, "_SLOTS", threading.BoundedSemaphore(3))
    rs = await asyncio.gather(
        *[app_client.get("/jobs/abc/apply-pack/cover-letter.pdf") for _ in range(3)]
    )
    assert [r.status_code for r in rs] == [500] * 3 and len(calls) == 1
    again = await app_client.get("/jobs/abc/apply-pack/cover-letter.pdf")
    assert again.status_code == 200 and len(calls) == 2


@pytest.mark.anyio
async def test_a_changed_pack_never_gets_the_old_pdf(monkeypatch):
    c = Counter(0.2)
    monkeypatch.setattr(pdf_compile, "_compile", c)
    monkeypatch.setattr(pdf_compile, "_SLOTS", threading.BoundedSemaphore(3))
    user, content = _user()
    other = content.model_copy(update={"tailored_summary": "A different summary."})
    k1 = pdf_compile.pdf_key("cv", user, "abc", content)
    k2 = pdf_compile.pdf_key("cv", user, "abc", other)
    assert k1 != k2 and k1 == pdf_compile.pdf_key("cv", user, "abc", content)


@pytest.mark.anyio
async def test_api_stays_responsive_during_compiles(app_client, monkeypatch):
    """No clock, so a busy machine cannot fail it: the compiles end only when the event loop
    says so. Work done on the loop itself would keep it from ever saying so."""
    loop_thread, released = threading.get_ident(), threading.Event()
    started, on_loop, in_time = threading.Event(), [], []
    build = jobs_routes.compile_apply_pack_cv_pdf

    def whole_build(*a, **k):  # the TeX is put together here too, not only compiled
        on_loop.append(threading.get_ident() == loop_thread)
        return build(*a, **k)

    def compile_(tex, timeout_s=60):
        started.set()
        in_time.append(all(in_time) and released.wait(15))
        return b"%PDF-1.4 fake", 1

    monkeypatch.setattr(jobs_routes, "compile_apply_pack_cv_pdf", whole_build)
    monkeypatch.setattr(pdf_compile, "_compile", compile_)
    monkeypatch.setattr(pdf_compile, "_SLOTS", threading.BoundedSemaphore(3))
    downloads = [
        asyncio.create_task(app_client.get(f"/jobs/j{i}/apply-pack/cv.pdf"))
        for i in range(6)
    ]
    assert await asyncio.to_thread(started.wait, 20)
    other = await app_client.get("/no-such-page")  # another request, while they compile
    assert other.status_code == 404 and not any(d.done() for d in downloads)
    released.set()
    await asyncio.gather(*downloads)
    assert in_time == [True] * 6 and on_loop == [False] * 6


@pytest.mark.anyio
async def test_other_threaded_work_is_not_starved_by_queued_compiles(monkeypatch):
    finish = threading.Event()  # no compile ends before this, so no clock is needed
    monkeypatch.setattr(pdf_compile, "_compile", lambda *a: finish.wait(30))
    monkeypatch.setattr(pdf_compile, "_SLOTS", threading.BoundedSemaphore(3))
    jobs = [
        asyncio.create_task(
            pdf_compile.compile_once(
                ("k", i), lambda: pdf_compile.compile_tex_to_pdf("x")
            )
        )
        for i in range(40)
    ]
    await asyncio.sleep(0.1)  # every worker thread is now busy or waiting for a slot
    try:  # e.g. a DNS check, an admin task
        assert await asyncio.wait_for(asyncio.to_thread(lambda: 1), 10) == 1
    finally:
        finish.set()
    await asyncio.gather(*jobs)


@pytest.mark.anyio
@needs_tectonic
async def test_downloads_for_several_roles_at_once_all_succeed_with_the_real_compiler(
    app_client,
):
    paths = [
        "/jobs/a/apply-pack/cv.pdf",
        "/jobs/b/apply-pack/cv.pdf",
        "/jobs/c/apply-pack/cover-letter.pdf",
        "/jobs/d/apply-pack/cv.pdf",
        "/jobs/e/apply-pack/cover-letter.pdf",
    ]
    t0 = time.time()
    rs = await asyncio.gather(*[app_client.get(p) for p in paths])
    assert [r.status_code for r in rs] == [200] * 5 and all(
        r.content[:4] == b"%PDF" for r in rs
    )
    assert time.time() - t0 < 40


@pytest.mark.anyio
@pytest.mark.parametrize(
    "path",
    [
        "/jobs/abc/apply-pack/cv.pdf",
        "/jobs/abc/apply-pack/cover-letter.pdf",
        "/users/cv-preview?preset=slate",
    ],
)
async def test_every_compile_route_answers_503_with_a_plain_message_when_busy(
    app_client, monkeypatch, path
):
    sem = threading.BoundedSemaphore(1)
    sem.acquire()
    monkeypatch.setattr(pdf_compile, "_SLOTS", sem)
    monkeypatch.setattr(settings, "latex_queue_wait_s", 0.2)
    from services import cv_preview

    cv_preview._CACHE.clear()
    r = await app_client.get(path)
    assert r.status_code == 503 and r.json()["detail"] == BUSY_MESSAGE


# ── building packs for several roles ──────────────────────────────────────────────────


@pytest.fixture
async def pack_env(mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "free_apply_pack_limit", 50)
    monkeypatch.setattr(settings, "credits_only", False)
    jobs_routes._apply_pack_tasks.clear()
    jobs_routes._user_pack_slots.clear()
    user_id = ObjectId()
    uid = str(user_id)
    await mongo_db.users.insert_one(
        {
            "_id": user_id,
            "email": "t@example.com",
            "cv": {"raw_text": "cv", "structured": {"name": "A"}},
        }
    )
    ids = []
    for i in range(4):
        r = await mongo_db.jobs.insert_one(
            {
                "crawled_by": uid,
                "title": f"Role {i}",
                "company": f"Co{i}",
                "url": f"https://x.test/{i}",
                "full_text": "Backend developer role. " * 60,
                "ratings": {uid: {"score": 8, "verdict": "ok"}},
            }
        )
        ids.append(str(r.inserted_id))
    calls, running = [], {"now": 0, "peak": 0}
    case = backend_case()

    async def fake_stream(job, user, rating, **k):
        calls.append(str(job["_id"]))
        running["now"] += 1
        running["peak"] = max(running["peak"], running["now"])
        await asyncio.sleep(0.5)
        running["now"] -= 1
        yield (
            "done",
            {
                "pack": "PACK",
                "ats": {"coverage": {}},
                "content": case["content"].model_dump(),
                "credits_used": 1,
            },
        )

    monkeypatch.setattr(jobs_routes, "generate_apply_pack_stream", fake_stream)
    app = FastAPI()
    app.include_router(jobs_routes.router)

    async def current():
        return await mongo_db.users.find_one({"_id": user_id})

    app.dependency_overrides[get_current_user] = current
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test", timeout=30
    ) as c:
        yield c, ids, calls, running, mongo_db, user_id


@pytest.mark.anyio
async def test_double_click_on_one_role_builds_once_and_charges_once(pack_env):
    c, ids, calls, running, db, uid = pack_env
    rs = await asyncio.gather(*[c.get(f"/jobs/{ids[0]}/apply-pack") for _ in range(4)])
    assert all("event: done" in r.text for r in rs)
    assert calls == [ids[0]]  # one generation, the other clicks joined it
    assert (await db.users.find_one({"_id": uid})).get("usage", {}).get(
        "apply_packs", 0
    ) == 1


@pytest.mark.anyio
async def test_two_roles_build_side_by_side_not_one_after_the_other(pack_env):
    c, ids, calls, running, db, uid = pack_env
    rs = await asyncio.gather(
        c.get(f"/jobs/{ids[0]}/apply-pack"), c.get(f"/jobs/{ids[1]}/apply-pack")
    )
    assert all("event: done" in r.text for r in rs) and sorted(calls) == sorted(ids[:2])
    assert running["peak"] == 2  # both were being built at the same moment


@pytest.mark.anyio
async def test_a_third_role_at_the_same_time_is_told_to_wait_and_is_not_charged(
    pack_env,
):
    c, ids, calls, running, db, uid = pack_env
    rs = await asyncio.gather(*[c.get(f"/jobs/{i}/apply-pack") for i in ids[:3]])
    codes = sorted(r.status_code for r in rs)
    assert codes == [200, 200, 429]
    refused = next(r for r in rs if r.status_code == 429)
    assert "can build at once" in refused.json()["detail"]
    assert (await db.users.find_one({"_id": uid})).get("usage", {}).get(
        "apply_packs", 0
    ) == 2
    again = await c.get(
        f"/jobs/{ids[2]}/apply-pack"
    )  # after the others finished it works
    assert again.status_code == 200 and "event: done" in again.text


# ── the jail: a template that tries to read files gets nothing ─────────────────────────
import os  # noqa: E402
from pathlib import Path  # noqa: E402

from services.pdf_compile import PdfCompileError, compile_tex_to_pdf  # noqa: E402


def _reader(path):
    return "\\documentclass{article}\\begin{document}\\input{%s}\\end{document}" % path


@pytest.fixture
def canary(tmp_path, monkeypatch):
    """A secret outside the compile folder, in a place a real attacker would aim at."""
    secret = tmp_path / ".env"
    secret.write_text("CANARY-SECRET-VALUE-12345\n")
    return secret


def test_the_jail_hides_files_outside_its_temp_folder(canary, monkeypatch):
    monkeypatch.setattr(settings, "latex_sandbox", "require")
    backend_env = Path(pdf_compile.__file__).resolve().parent.parent / ".env"
    for target in (
        str(canary),
        "../.env",
        "../../.env",
        "/etc/passwd",
        str(backend_env),
        "/proc/self/environ",
        os.path.expanduser("~/.bashrc"),
    ):
        with pytest.raises(PdfCompileError):
            compile_tex_to_pdf(
                _reader(target)
            )  # file not found inside the jail, so no PDF at all


@needs_tectonic
def test_the_same_template_does_leak_without_the_jail_so_the_test_is_meaningful(
    canary, monkeypatch
):
    monkeypatch.setattr(settings, "latex_sandbox", "off")
    pdf, _ = compile_tex_to_pdf(_reader(str(canary)))
    import fitz

    text = fitz.open(stream=pdf, filetype="pdf")[0].get_text()
    assert "CANARY" in text  # proves the read works when unconfined


def test_the_jail_has_no_network_and_a_read_only_cache(monkeypatch):
    cmd = pdf_compile._sandbox_command(Path("/tmp/x"))
    assert "--unshare-all" in cmd and "--share-net" not in cmd and "--clearenv" in cmd
    i = cmd.index("/opt/tectonic/cache")
    assert cmd[i - 2] == "--ro-bind"  # cache cannot be poisoned by a template
    binds = [cmd[j + 1] for j, a in enumerate(cmd) if a in ("--ro-bind", "--bind")]
    home = os.path.expanduser("~")
    assert not any(b == home or b == "/" or b.endswith("/.env") for b in binds)


def test_a_missing_sandbox_fails_closed_not_open(monkeypatch):
    monkeypatch.setattr(settings, "latex_sandbox", "require")
    monkeypatch.setattr(pdf_compile.shutil, "which", lambda name: None)
    with pytest.raises(PdfCompileError, match="sandbox"):
        compile_tex_to_pdf("x")


@needs_tectonic
def test_the_selfcheck_passes_through_the_real_jail():
    assert pdf_compile.sandbox_selfcheck() == {"ok": True, "error": ""}


def test_only_the_known_modules_compile_latex_and_every_route_that_does_catches_the_busy_error():
    import re as _re

    root = Path(pdf_compile.__file__).resolve().parent.parent
    callers = sorted(
        str(p.relative_to(root))
        for p in list((root / "services").glob("*.py"))
        + list((root / "routes").glob("*.py"))
        if p.name != "pdf_compile.py"
        and _re.search(r"\bcompile_tex_to_pdf\b", p.read_text())
    )
    assert callers == ["services/cv_latex_boilerplate.py", "services/cv_preview.py"]
    for route in ("routes/jobs.py", "routes/users.py"):
        assert "PdfBusyError" in (root / route).read_text()


@pytest.mark.anyio
async def test_startup_records_the_sandbox_check_for_admin(monkeypatch):
    from services import model_health

    async def no_models(*a, **k):
        return {}

    monkeypatch.setattr(model_health, "check_default_models", no_models)
    monkeypatch.setattr(
        pdf_compile,
        "sandbox_selfcheck",
        lambda: {"ok": False, "error": "bwrap missing"},
    )
    await model_health._safe_check()
    assert model_health.HEALTH["latex"] == {"ok": False, "error": "bwrap missing"}


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["cv", "cover-letter"])
async def test_the_user_is_told_which_letters_cannot_print(
    app_client, monkeypatch, kind
):
    def refuse(tex, timeout_s=60):
        raise pdf_compile.PdfGlyphError("ᚠ")

    monkeypatch.setattr(pdf_compile, "_compile", refuse)
    monkeypatch.setattr(pdf_compile, "_SLOTS", threading.BoundedSemaphore(3))
    r = await app_client.get(f"/jobs/abc/apply-pack/{kind}.pdf")
    assert r.status_code == 500 and "ᚠ" in r.json()["detail"]
