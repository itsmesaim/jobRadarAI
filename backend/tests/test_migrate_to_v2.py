"""scripts/migrate_to_v2.py on throwaway local databases with made-up users."""

import os
import importlib.util
import secrets
import subprocess
import sys
from pathlib import Path

import pytest
from bson import ObjectId
from pymongo import MongoClient

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "migrate_to_v2.py"
spec = importlib.util.spec_from_file_location("migrate_to_v2", SCRIPT)
mig = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mig)

GOOD_TEX = "\\documentclass{article}\\begin{document}NAME_PLACEHOLDER {{{SUMMARY_PLACEHOLDER}}} {{{EXPERIENCE_PLACEHOLDER}}}\\end{document}"
BAD_TEX = GOOD_TEX.replace("NAME_PLACEHOLDER", "NAME_PLACEHOLDER \\input{/etc/passwd}")


@pytest.fixture
def dbs():
    try:
        from config import settings

        client = MongoClient(settings.mongo_uri, serverSelectionTimeoutMS=1500)
        client.admin.command("ping")
    except Exception as exc:
        if os.environ.get(
            "CI"
        ):  # in CI a missing database is a failure, not a quiet skip
            pytest.fail(f"MongoDB not available in CI: {exc}")
        pytest.skip(f"local MongoDB not available: {exc}")
    tag = secrets.token_hex(4)
    src, dst = f"jobradar_pytest_mig_src_{tag}", f"jobradar_pytest_mig_dst_{tag}"
    s = client[src]
    a, b, c = ObjectId(), ObjectId(), ObjectId()
    s.users.insert_many(
        [
            {
                "_id": a,
                "email": "ada.made.up@example.com",
                "name": "Ada",
                "password_hash": "HASH-A",
                "token_version": 3,
                "usage": {"searches": 2, "ratings": 9},
                "tasks": {"crawl": "x"},
                "credits_topup": {"tokens": 500, "used": 5},
                "cv_latex_template": GOOD_TEX,
                "cv_latex_template_name": "mine.tex",
                "cv": {"raw_text": "PRIVATE CV TEXT"},
            },
            {
                "_id": b,
                "email": "bo.made.up@example.com",
                "name": "Bo",
                "password_hash": "HASH-B",
                "cv_latex_template": BAD_TEX,
                "cv_latex_template_name": "evil.tex",
                "cv_latex_template_updated_at": "now",
            },
            {
                "_id": c,
                "email": "cy.made.up@example.com",
                "name": "Cy",
                "password_hash": "HASH-C",
            },
        ]
    )
    ua, ub = str(a), str(b)
    s.jobs.insert_many(
        [
            {
                "crawled_by": ua,
                "url_hash": "1",
                "title": "saved",
                f"status_{ua}": "SAVED",
                "apply_pack_generating": {ua: "now"},
            },
            {
                "crawled_by": ua,
                "url_hash": "2",
                "title": "applied",
                f"status_{ua}": "APPLIED",
            },
            {
                "crawled_by": ua,
                "url_hash": "3",
                "title": "chatted",
                "job_threads": {ua: [{"role": "user", "content": "hi"}]},
            },
            {
                "crawled_by": ua,
                "url_hash": "4",
                "title": "never touched",
                f"status_{ua}": "NEW",
            },
            {"crawled_by": ua, "url_hash": "5", "title": "untouched, no status"},
            {
                "crawled_by": ub,
                "url_hash": "6",
                "title": "rejected",
                f"status_{ub}": "REJECTED",
                f"rejection_reason_{ub}": "too senior",
            },
        ]
    )
    s.rating_models.insert_many(
        [
            {
                "provider": "mistral",
                "model": "good-model",
                "purpose": "rating",
                "is_default": True,
            },
            {
                "provider": "mistral",
                "model": "bad model!!",
                "purpose": "rating",
                "is_default": False,
            },
            {
                "provider": "nonsense",
                "model": "x1",
                "purpose": "apply_pack",
                "is_default": True,
            },
            {
                "provider": "openai",
                "model": "",
                "purpose": "cv_parsing",
                "is_default": False,
            },
        ]
    )
    yield client, src, dst
    client.drop_database(src)
    client.drop_database(dst)


def test_dry_run_reports_counts_and_writes_nothing(dbs):
    client, src, dst = dbs
    out = mig.migrate(client, src, dst, apply=False)
    assert out["mode"] == "dry-run" and out["users"] == 3 and out["jobs_seen"] == 6
    assert out["jobs_copied"] == 4 and out["jobs_skipped_not_acted_on"] == 2
    assert (
        out["templates_checked"] == 2
        and out["templates_failed"] == 1
        and out["templates_copied"] == 1
    )
    assert (
        out["users_with_remaining_topup"] == 1
        and out["old_topup_tokens_remaining"] == 495
    )
    assert (
        out["models"] == 4
        and out["models_default_cleared"] == 2
        and out["models_invalid_shape"] == 3
    )
    assert dst not in client.list_database_names()  # not even created


def test_apply_copies_users_with_reset_usage_no_sessions_and_a_failing_template_left_out(
    dbs,
):
    client, src, dst = dbs
    mig.migrate(client, src, dst, apply=True)
    d = client[dst]
    assert d.users.count_documents({}) == 3
    ada = d.users.find_one({"name": "Ada"})
    assert "usage" not in ada and "tasks" not in ada
    assert ada["token_version"] == 4  # old sessions and reset links stop working
    assert (
        ada["password_hash"] == "HASH-A" and "credits_topup" not in ada
    )  # regranted by hand, never copied
    assert (
        ada["cv_latex_template"] == GOOD_TEX
        and ada["cv"]["raw_text"] == "PRIVATE CV TEXT"
    )
    bo = d.users.find_one({"name": "Bo"})
    assert (
        not any(k in bo for k in mig.TEMPLATE_FIELDS) and bo["token_version"] == 2
    )  # missing counted as 1
    assert client[src].users.find_one({"name": "Ada"})["usage"] == {
        "searches": 2,
        "ratings": 9,
    }  # source untouched


def test_only_saved_applied_and_noted_jobs_are_copied(dbs):
    client, src, dst = dbs
    mig.migrate(client, src, dst, apply=True)
    titles = {j["title"] for j in client[dst].jobs.find({})}
    assert titles == {"saved", "applied", "chatted", "rejected"}
    assert "apply_pack_generating" not in client[dst].jobs.find_one({"title": "saved"})


def test_models_are_copied_with_no_default_and_bad_names_are_counted(dbs):
    client, src, dst = dbs
    out = mig.migrate(
        client, src, dst, apply=True, probe=lambda p, m: {"ok": m != "good-model"}
    )
    assert client[dst].rating_models.count_documents({}) == 4
    assert client[dst].rating_models.count_documents({"is_default": True}) == 0
    assert (
        out["models_rejected_by_provider"] == 1
    )  # only the well-formed name reached the provider check


def test_running_it_twice_changes_nothing_the_second_time(dbs):
    client, src, dst = dbs
    mig.migrate(client, src, dst, apply=True)
    first = {
        c: client[dst][c].count_documents({})
        for c in ("users", "jobs", "rating_models")
    }
    mig.migrate(client, src, dst, apply=True)
    assert {c: client[dst][c].count_documents({}) for c in first} == first


def test_same_source_and_target_is_refused(dbs):
    client, src, _ = dbs
    with pytest.raises(ValueError):
        mig.migrate(client, src, src, apply=True)


def test_the_command_line_prints_counts_only_and_defaults_to_dry_run(dbs):
    _, src, dst = dbs
    r = subprocess.run(
        [sys.executable, str(SCRIPT), "--source-db", src, "--target-db", dst],
        capture_output=True,
        text=True,
        cwd=SCRIPT.parent.parent,
    )
    assert (
        r.returncode == 0
        and "Dry run: nothing was written" in r.stdout
        and "users: 3" in r.stdout
    )
    for secret in ("example.com", "HASH-", "PRIVATE CV", "Ada", "Bo", "Cy"):
        assert secret not in r.stdout + r.stderr
    same = subprocess.run(
        [sys.executable, str(SCRIPT), "--source-db", src, "--target-db", src],
        capture_output=True,
        text=True,
        cwd=SCRIPT.parent.parent,
    )
    assert same.returncode == 2


def test_prices_and_price_history_are_copied_and_nothing_else_leaks(dbs):
    client, src, dst = dbs
    s = client[src]
    s.ai_prices.insert_one(
        {
            "_id": "openai|m1",
            "provider": "openai",
            "model": "m1",
            "input_per_m": 1.0,
            "output_per_m": 2.0,
        }
    )
    s.ai_price_history.insert_many(
        [
            {
                "provider": "openai",
                "model": "m1",
                "input_per_m": 0.5,
                "output_per_m": 1.0,
                "source": "admin",
            },
            {
                "provider": "openai",
                "model": "m1",
                "input_per_m": 1.0,
                "output_per_m": 2.0,
                "source": "admin",
            },
        ]
    )
    dry = mig.migrate(client, src, dst, apply=False)
    assert (
        dry["prices"] == 1
        and dry["price_history"] == 2
        and dst not in client.list_database_names()
    )
    mig.migrate(client, src, dst, apply=True)
    d = client[dst]
    assert d.ai_prices.find_one({"_id": "openai|m1"})["input_per_m"] == 1.0
    assert d.ai_price_history.count_documents({}) == 2
    assert (
        d.ai_usage_log.count_documents({}) == 0
        and d.ai_settings.count_documents({}) == 0
    )
    mig.migrate(client, src, dst, apply=True)  # twice changes nothing
    assert d.ai_price_history.count_documents({}) == 2
