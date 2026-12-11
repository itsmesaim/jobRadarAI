"""No user email address reaches server logs or stdout. Made-up addresses only."""

import ast
import pathlib
import smtplib

import httpx
import pytest
from fastapi import FastAPI

from core import rate_limit
from routes import auth

ROOT = pathlib.Path(__file__).resolve().parent.parent
LOG_NAMES = {"print", "debug", "info", "warning", "error", "exception", "critical"}
ALLOWED = {
    ("main.py", "[startup] SMTP ready")
}  # the operator's own sender address, not a user's


def _log_calls_naming_email():
    hits = []
    for p in ROOT.rglob("*.py"):
        rel = p.relative_to(ROOT).as_posix()
        if rel.startswith(("tests/", "scripts/", ".venv/")) or "__pycache__" in rel:
            continue
        src = p.read_text()
        for n in ast.walk(ast.parse(src)):
            if not isinstance(n, ast.Call):
                continue
            f = n.func
            name = f.id if isinstance(f, ast.Name) else getattr(f, "attr", "")
            if name not in LOG_NAMES:
                continue
            if isinstance(f, ast.Attribute) and not (
                isinstance(f.value, ast.Name)
                and f.value.id in ("log", "logger", "logging")
            ):
                continue
            text = ast.get_source_segment(src, n) or ""
            for sub in ast.walk(n):
                nm = sub.id if isinstance(sub, ast.Name) else getattr(sub, "attr", None)
                if isinstance(sub, ast.Constant) and sub.value == "email":
                    nm = "email"
                if nm and "email" in nm.lower():
                    if not any(rel == a and b in text for a, b in ALLOWED):
                        hits.append(f"{rel}:{n.lineno}")
                    break
    return hits


def test_no_log_or_print_call_references_an_email():
    assert _log_calls_naming_email() == []


@pytest.mark.anyio
async def test_failed_reset_mail_logs_neither_address_nor_smtp_error_text(
    mongo_db, monkeypatch, capsys, caplog
):
    addr = "leaky.tester@example.com"

    def boom(**kw):
        raise smtplib.SMTPRecipientsRefused({kw["to_email"]: (550, b"no such user")})

    monkeypatch.setattr(auth, "smtp_configured", lambda: True)
    monkeypatch.setattr(auth, "send_password_reset_email", boom)
    rate_limit._hits.clear()
    app = FastAPI()
    app.include_router(auth.router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        r = await c.post(
            "/auth/register",
            json={"name": "Riley Tester", "email": addr, "password": "TestPass123!"},
        )
        assert r.status_code == 201
        r = await c.post("/auth/forgot-password", json={"email": addr})
        assert r.status_code == 200
    out = capsys.readouterr()
    everything = out.out + out.err + caplog.text
    assert addr not in everything and "leaky.tester" not in everything
    assert "SMTPRecipientsRefused" in everything  # the error kind is still logged
