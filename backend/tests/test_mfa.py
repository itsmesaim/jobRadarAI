"""Two-step sign-in (TOTP). Throwaway database, made-up users, a fake clock for code steps."""

import logging
import time
from types import SimpleNamespace

import httpx
import pyotp
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI

import database
from config import settings
from scripts.create_admin import create_admin
from core import rate_limit
from routes import admin as admin_routes
from routes import auth, users as users_routes
from services import mfa


@pytest.fixture
def anyio_backend():
    return "asyncio"


class Clock:
    t = 1_900_000_000.0


@pytest.fixture
async def api(mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "mfa_encryption_key", Fernet.generate_key().decode())
    monkeypatch.setattr(settings, "admin_email", "boss@example.com")
    monkeypatch.setattr(settings, "admin_secret_path", "adm")
    Clock.t = 1_900_000_000.0
    monkeypatch.setattr(mfa, "time", SimpleNamespace(time=lambda: Clock.t))
    rate_limit._hits.clear()
    await mongo_db.users.create_index("email", unique=True)
    app = FastAPI()
    app.include_router(auth.router)
    app.include_router(users_routes.router)
    app.include_router(admin_routes.router, prefix="/adm")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        yield c, mongo_db


PW = "TestPass123!"


async def _register(c, email):
    if email == settings.admin_email:  # sign-up refuses it: made by the server script
        await create_admin(database.get_database(), email, "Boss Tester", PW)
        r = await c.post("/auth/login", json={"email": email, "password": PW})
        assert r.status_code == 200
        return r.json()["access_token"]
    r = await c.post(
        "/auth/register",
        json={"name": email.split("@")[0] + " Tester", "email": email, "password": PW},
    )
    assert r.status_code == 201
    return r.json()["access_token"]


def _auth(tok):
    return {"Authorization": f"Bearer {tok}"}


def _code(secret, offset=0):
    return pyotp.TOTP(secret).at(Clock.t + offset * 30)


async def _enable(c, email):
    """Registers and turns MFA on. Returns (token, secret, recovery_codes)."""
    tok = await _register(c, email)
    start = (await c.post("/auth/mfa/setup/start", headers=_auth(tok))).json()
    r = await c.post(
        "/auth/mfa/setup/confirm",
        headers=_auth(tok),
        json={"code": _code(start["secret"])},
    )
    assert r.status_code == 200, r.text
    return r.json()["access_token"], start["secret"], r.json()["recovery_codes"]


async def _login(c, email):
    return await c.post("/auth/login", json={"email": email, "password": PW})


@pytest.mark.anyio
async def test_setup_needs_a_valid_code_and_only_then_turns_on(api):
    c, db = api
    tok = await _register(c, "a@example.com")
    start = await c.post("/auth/mfa/setup/start", headers=_auth(tok))
    body = start.json()
    assert (
        start.status_code == 200
        and body["secret"]
        and "<svg" in body["qr_svg"]
        and body["otpauth_uri"].startswith("otpauth://totp/")
    )
    assert (await c.get("/auth/mfa/status", headers=_auth(tok))).json()[
        "enabled"
    ] is False
    assert (
        "access_token" in (await _login(c, "a@example.com")).json()
        and (await _login(c, "a@example.com")).json()["access_token"]
    )  # still off
    bad = await c.post(
        "/auth/mfa/setup/confirm", headers=_auth(tok), json={"code": "000000"}
    )
    assert bad.status_code == 400
    ok = await c.post(
        "/auth/mfa/setup/confirm",
        headers=_auth(tok),
        json={"code": _code(body["secret"])},
    )
    assert (
        ok.status_code == 200
        and len(ok.json()["recovery_codes"]) == 10
        and len(set(ok.json()["recovery_codes"])) == 10
    )
    # the old session died (token_version bumped), the new one works
    assert (await c.get("/auth/me", headers=_auth(tok))).status_code == 401
    assert (await c.get("/auth/me", headers=_auth(ok.json()["access_token"]))).json()[
        "mfaEnabled"
    ] is True


@pytest.mark.anyio
async def test_login_gives_only_a_pending_token_that_calls_nothing_else(api):
    c, _ = api
    _, secret, _ = await _enable(c, "b@example.com")
    r = (await _login(c, "b@example.com")).json()
    assert r["mfa_required"] is True and not r["access_token"] and r["mfa_token"]
    for path in ("/auth/me", "/auth/mfa/status", "/users/ai-models"):
        assert (await c.get(path, headers=_auth(r["mfa_token"]))).status_code == 401
    Clock.t += 30
    ok = await c.post(
        "/auth/mfa/verify", json={"mfa_token": r["mfa_token"], "code": _code(secret)}
    )
    assert ok.status_code == 200 and ok.json()["access_token"]
    assert (
        await c.get("/auth/me", headers=_auth(ok.json()["access_token"]))
    ).status_code == 200
    # an access token is not accepted as a pending token
    assert (
        await c.post(
            "/auth/mfa/verify",
            json={"mfa_token": ok.json()["access_token"], "code": _code(secret)},
        )
    ).status_code == 401


@pytest.mark.anyio
async def test_wrong_code_and_reused_code_fail_and_one_step_of_drift_is_allowed(api):
    c, _ = api
    _, secret, _ = await _enable(c, "c@example.com")
    Clock.t += 90
    pend = (await _login(c, "c@example.com")).json()["mfa_token"]
    assert (
        await c.post(
            "/auth/mfa/verify",
            json={
                "mfa_token": pend,
                "code": "123456" if _code(secret) != "123456" else "654321",
            },
        )
    ).status_code == 401
    assert (
        await c.post(
            "/auth/mfa/verify", json={"mfa_token": pend, "code": _code(secret, -1)}
        )
    ).status_code == 200  # a step behind
    pend2 = (await _login(c, "c@example.com")).json()["mfa_token"]
    assert (
        await c.post(
            "/auth/mfa/verify", json={"mfa_token": pend2, "code": _code(secret, -1)}
        )
    ).status_code == 401  # replay
    assert (
        await c.post(
            "/auth/mfa/verify", json={"mfa_token": pend2, "code": _code(secret, -2)}
        )
    ).status_code == 401  # two steps off
    assert (
        await c.post(
            "/auth/mfa/verify", json={"mfa_token": pend2, "code": _code(secret, 1)}
        )
    ).status_code == 200  # a step ahead


@pytest.mark.anyio
async def test_recovery_codes_work_once_and_are_stored_hashed(api):
    c, db = api
    _, secret, codes = await _enable(c, "d@example.com")
    stored = (await db.users.find_one({"email": "d@example.com"}))["mfa"]["recovery"]
    assert len(stored) == 10 and not any(
        code.replace("-", "") in str(stored) for code in codes
    )
    pend = (await _login(c, "d@example.com")).json()["mfa_token"]
    assert (
        await c.post("/auth/mfa/verify", json={"mfa_token": pend, "code": codes[0]})
    ).status_code == 200
    pend = (await _login(c, "d@example.com")).json()["mfa_token"]
    assert (
        await c.post("/auth/mfa/verify", json={"mfa_token": pend, "code": codes[0]})
    ).status_code == 401  # used
    assert (
        await c.post(
            "/auth/mfa/verify", json={"mfa_token": pend, "code": codes[1].upper()}
        )
    ).status_code == 200  # another one, any case


@pytest.mark.anyio
async def test_code_step_is_rate_limited_and_locks_after_repeated_failures(api):
    c, db = api
    _, secret, _ = await _enable(c, "e@example.com")
    pend = (await _login(c, "e@example.com")).json()["mfa_token"]
    codes = []
    for _ in range(7):
        r = await c.post("/auth/mfa/verify", json={"mfa_token": pend, "code": "111111"})
        codes.append(r.status_code)
    assert codes[:5] == [401] * 5 and 429 in codes
    Clock.t += 30
    # locked even with the right code, and the lock is stored (survives a restart)
    rate_limit._hits.clear()
    r = await c.post(
        "/auth/mfa/verify", json={"mfa_token": pend, "code": _code(secret)}
    )
    assert r.status_code == 429
    assert (await db.users.find_one({"email": "e@example.com"}))["mfa"]["locked_until"]


@pytest.mark.anyio
async def test_per_ip_limit_and_garbage_tokens_look_the_same_as_a_wrong_code(api):
    c, _ = api
    await _enable(c, "f@example.com")
    first = await c.post(
        "/auth/mfa/verify", json={"mfa_token": "garbage", "code": "123456"}
    )
    unknown = await c.post(
        "/auth/login", json={"email": "nobody@example.com", "password": PW}
    )
    wrong_pw = await c.post(
        "/auth/login", json={"email": "f@example.com", "password": "nope-nope-1"}
    )
    assert (
        first.status_code == 401
        and first.json()["detail"]
        == "That code did not work. Check the code and try again."
    )
    assert (
        unknown.status_code == wrong_pw.status_code == 401
        and unknown.json() == wrong_pw.json()
    )
    statuses = [
        (
            await c.post(
                "/auth/mfa/verify", json={"mfa_token": "garbage", "code": "123456"}
            )
        ).status_code
        for _ in range(12)
    ]
    assert 429 in statuses


@pytest.mark.anyio
async def test_admin_without_mfa_reaches_only_the_setup_pages(api):
    c, db = api
    tok = await _register(c, "boss@example.com")
    for path in (
        "/adm/ai-models",
        "/adm/billing",
        "/users/ai-models",
        "/auth/change-password",
    ):
        r = await (
            c.post(path, headers=_auth(tok), json={})
            if path.endswith("password")
            else c.get(path, headers=_auth(tok))
        )
        assert r.status_code == 403 and "MFA_REQUIRED" in r.json()["detail"], path
    me = (await c.get("/auth/me", headers=_auth(tok))).json()
    assert me["isAdmin"] and me["mfaRequired"] and not me["mfaEnabled"]
    start = (await c.post("/auth/mfa/setup/start", headers=_auth(tok))).json()
    new = (
        await c.post(
            "/auth/mfa/setup/confirm",
            headers=_auth(tok),
            json={"code": _code(start["secret"])},
        )
    ).json()["access_token"]
    assert (await c.get("/adm/ai-models", headers=_auth(new))).status_code == 200


@pytest.mark.anyio
async def test_admin_cannot_turn_mfa_off(api):
    c, _ = api
    tok = await _register(c, "boss@example.com")
    start = (await c.post("/auth/mfa/setup/start", headers=_auth(tok))).json()
    new = (
        await c.post(
            "/auth/mfa/setup/confirm",
            headers=_auth(tok),
            json={"code": _code(start["secret"])},
        )
    ).json()["access_token"]
    Clock.t += 30
    r = await c.post(
        "/auth/mfa/disable",
        headers=_auth(new),
        json={"password": PW, "code": _code(start["secret"])},
    )
    assert r.status_code == 403


@pytest.mark.anyio
async def test_password_reset_does_not_bypass_mfa_and_kills_old_tokens(api):
    c, _ = api
    tok, secret, _ = await _enable(c, "g@example.com")
    from core.security import create_password_reset_token

    uid = (await c.get("/auth/me", headers=_auth(tok))).json()["id"]
    rt = create_password_reset_token(uid, 2)  # token_version is 2 after setup
    assert (
        await c.post(
            "/auth/reset-password",
            json={"token": rt, "new_password": "BrandNew-Pass-9!"},
        )
    ).status_code == 200
    assert (await c.get("/auth/me", headers=_auth(tok))).status_code == 401
    r = await c.post(
        "/auth/login", json={"email": "g@example.com", "password": "BrandNew-Pass-9!"}
    )
    assert r.json()["mfa_required"] is True and not r.json()["access_token"]


@pytest.mark.anyio
async def test_turning_off_needs_password_and_code_and_signs_other_sessions_out(api):
    c, db = api
    tok, secret, _ = await _enable(c, "h@example.com")
    Clock.t += 30
    assert (
        await c.post(
            "/auth/mfa/disable",
            headers=_auth(tok),
            json={"password": "wrong-pass-1", "code": _code(secret)},
        )
    ).status_code == 400
    assert (
        await c.post(
            "/auth/mfa/disable",
            headers=_auth(tok),
            json={"password": PW, "code": "000000"},
        )
    ).status_code == 400
    r = await c.post(
        "/auth/mfa/disable",
        headers=_auth(tok),
        json={"password": PW, "code": _code(secret)},
    )
    assert r.status_code == 200
    assert (
        await c.get("/auth/me", headers=_auth(tok))
    ).status_code == 401  # old token dead
    assert (await c.get("/auth/me", headers=_auth(r.json()["access_token"]))).json()[
        "mfaEnabled"
    ] is False
    assert "mfa" not in await db.users.find_one({"email": "h@example.com"})
    assert (await _login(c, "h@example.com")).json()[
        "access_token"
    ]  # plain login again


@pytest.mark.anyio
async def test_regenerating_recovery_codes_needs_a_code_and_voids_the_old_ones(api):
    c, _ = api
    tok, secret, old = await _enable(c, "i@example.com")
    assert (
        await c.post(
            "/auth/mfa/recovery/regenerate", headers=_auth(tok), json={"code": old[0]}
        )
    ).status_code == 400  # recovery code is not enough
    Clock.t += 30
    r = await c.post(
        "/auth/mfa/recovery/regenerate",
        headers=_auth(tok),
        json={"code": _code(secret)},
    )
    assert (
        r.status_code == 200
        and len(r.json()["recovery_codes"]) == 10
        and not set(r.json()["recovery_codes"]) & set(old)
    )
    pend = (await _login(c, "i@example.com")).json()["mfa_token"]
    assert (
        await c.post("/auth/mfa/verify", json={"mfa_token": pend, "code": old[1]})
    ).status_code == 401
    assert (
        await c.post(
            "/auth/mfa/verify",
            json={"mfa_token": pend, "code": r.json()["recovery_codes"][0]},
        )
    ).status_code == 200


@pytest.mark.anyio
async def test_the_secret_is_encrypted_and_never_returned_or_logged_after_setup(
    api, caplog, capsys
):
    c, db = api
    caplog.set_level(logging.DEBUG)
    tok = await _register(c, "j@example.com")
    start = (await c.post("/auth/mfa/setup/start", headers=_auth(tok))).json()
    secret = start["secret"]
    conf = await c.post(
        "/auth/mfa/setup/confirm", headers=_auth(tok), json={"code": _code(secret)}
    )
    new = conf.json()["access_token"]
    seen = [conf.text]
    for path in ("/auth/me", "/auth/mfa/status"):
        seen.append((await c.get(path, headers=_auth(new))).text)
    seen.append((await _login(c, "j@example.com")).text)
    doc = await db.users.find_one({"email": "j@example.com"})
    assert (
        secret not in "".join(seen)
        and secret not in str(doc)
        and doc["mfa"]["secret_enc"] != secret
    )
    assert mfa.decrypt_secret(doc["mfa"]["secret_enc"]) == secret
    out = capsys.readouterr()
    assert secret not in caplog.text and secret not in out.out and secret not in out.err
    # a different key cannot read it
    settings.mfa_encryption_key = Fernet.generate_key().decode()
    assert mfa.decrypt_secret(doc["mfa"]["secret_enc"]) is None


@pytest.mark.anyio
async def test_another_user_cannot_touch_someone_elses_mfa(api):
    c, db = api
    _, secret, codes = await _enable(c, "k@example.com")
    other = await _register(c, "l@example.com")
    assert (await c.get("/auth/mfa/status", headers=_auth(other))).json()[
        "enabled"
    ] is False
    assert (
        await c.post(
            "/auth/mfa/disable",
            headers=_auth(other),
            json={"password": PW, "code": _code(secret)},
        )
    ).status_code == 400
    assert (
        await c.post(
            "/auth/mfa/recovery/regenerate",
            headers=_auth(other),
            json={"code": _code(secret)},
        )
    ).status_code == 400
    assert (
        await c.post(
            "/auth/mfa/setup/confirm",
            headers=_auth(other),
            json={"code": _code(secret)},
        )
    ).status_code == 400  # not their secret
    assert (await db.users.find_one({"email": "k@example.com"}))["mfa"][
        "enabled"
    ] is True
    assert (await _login(c, "k@example.com")).json()["mfa_required"] is True


@pytest.mark.anyio
async def test_existing_users_without_mfa_log_in_as_before(api):
    c, _ = api
    await _register(c, "m@example.com")
    r = await _login(c, "m@example.com")
    assert (
        r.status_code == 200
        and r.json()["access_token"]
        and r.json()["mfa_required"] is False
        and r.json()["mfa_token"] is None
    )


@pytest.mark.anyio
async def test_setup_is_refused_when_the_server_key_is_missing(api, monkeypatch):
    c, _ = api
    tok = await _register(c, "n@example.com")
    monkeypatch.setattr(settings, "mfa_encryption_key", "")
    r = await c.post("/auth/mfa/setup/start", headers=_auth(tok))
    assert r.status_code == 503 and "MFA_ENCRYPTION_KEY" in r.json()["detail"]
    assert (await c.get("/auth/mfa/status", headers=_auth(tok))).json()[
        "available"
    ] is False
