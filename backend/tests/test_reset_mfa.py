"""scripts/reset_mfa.py: emergency reset, run on the server. Throwaway database, made-up users."""

import os
import secrets
import subprocess
import sys
from pathlib import Path

import pytest
from bson import ObjectId
from pymongo import MongoClient

BACKEND = Path(__file__).resolve().parent.parent
SCRIPT = BACKEND / "scripts" / "reset_mfa.py"


@pytest.fixture
def db():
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
    name = f"jobradar_pytest_reset_{secrets.token_hex(4)}"
    d = client[name]
    d.users.insert_many(
        [
            {
                "_id": ObjectId(),
                "email": "lost@example.com",
                "token_version": 4,
                "mfa": {
                    "enabled": True,
                    "secret_enc": "ENCRYPTED-BLOB",
                    "recovery": ["h1", "h2"],
                    "last_counter": 9,
                },
                "mfa_pending": {"secret_enc": "X"},
            },
            {
                "_id": ObjectId(),
                "email": "other@example.com",
                "token_version": 2,
                "mfa": {
                    "enabled": True,
                    "secret_enc": "OTHER-BLOB",
                    "recovery": ["h3"],
                },
            },
        ]
    )
    yield name, d
    client.drop_database(name)


def run(db_name, *args, key=""):
    env = {
        **os.environ,
        "MFA_ENCRYPTION_KEY": key,
    }  # missing or wrong key must not matter
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args, "--db", db_name],
        cwd=BACKEND,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_it_refuses_without_confirm_and_changes_nothing(db):
    name, d = db
    r = run(name, "lost@example.com")
    assert r.returncode == 2 and "--confirm" in r.stdout
    assert d.users.find_one({"email": "lost@example.com"})["mfa"]["enabled"] is True
    assert d.mfa_reset_log.count_documents({}) == 0


@pytest.mark.parametrize("key", ["", "not-a-valid-fernet-key"])
def test_it_resets_only_that_account_even_with_a_missing_or_wrong_key(db, key):
    name, d = db
    r = run(name, "Lost@Example.com", "--confirm", key=key)
    assert r.returncode == 0 and r.stdout.strip() == "MFA reset done for that account."
    u = d.users.find_one({"email": "lost@example.com"})
    assert (
        "mfa" not in u and "mfa_pending" not in u and u["token_version"] == 5
    )  # sessions die
    other = d.users.find_one({"email": "other@example.com"})
    assert other["mfa"]["enabled"] is True and other["token_version"] == 2
    log = list(d.mfa_reset_log.find({}))
    assert len(log) == 1 and log[0]["user_id"] == str(u["_id"])
    assert "ENCRYPTED-BLOB" not in r.stdout + r.stderr + str(log)


def test_unknown_email_changes_nothing(db):
    name, d = db
    r = run(name, "nobody@example.com", "--confirm")
    assert r.returncode == 1 and "Nothing changed" in r.stdout
    assert d.users.count_documents({"mfa.enabled": True}) == 2


def test_no_http_route_or_app_code_can_reach_it():
    for py in (
        list((BACKEND / "routes").glob("*.py"))
        + list((BACKEND / "services").glob("*.py"))
        + [BACKEND / "main.py", BACKEND / "deps.py"]
    ):
        assert "reset_mfa" not in py.read_text(), py
