"""Two-step sign-in with an authenticator app (TOTP, RFC 6238).

The secret is encrypted at rest with MFA_ENCRYPTION_KEY from .env (never stored in the code or
the database) and is shown to the user exactly once, at setup. Recovery codes are random, shown
once and stored only as keyed hashes. A code that was accepted once cannot be used again (replay
guard on the 30-second step counter, recovery codes are deleted when used).
"""

import hashlib
import hmac
import secrets
import time
from datetime import datetime, timedelta, timezone

import re

import pyotp
import segno
from cryptography.fernet import Fernet, InvalidToken

from config import settings
from database import get_database

ISSUER = settings.app_name
STEP = 30
RECOVERY_COUNT = 10
MAX_FAILURES = 5
LOCK_MINUTES = 10
_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # no look-alikes


class MfaNotConfigured(Exception):
    """MFA_ENCRYPTION_KEY is missing or not a valid key."""


def _fernet() -> Fernet:
    key = (settings.mfa_encryption_key or "").strip()
    if not key:
        raise MfaNotConfigured("MFA_ENCRYPTION_KEY is not set on the server.")
    try:
        return Fernet(key.encode())
    except Exception as e:  # wrong length or characters
        raise MfaNotConfigured("MFA_ENCRYPTION_KEY is not a valid key.") from e


def is_configured() -> bool:
    try:
        _fernet()
        return True
    except MfaNotConfigured:
        return False


def encrypt_secret(secret: str) -> str:
    return _fernet().encrypt(secret.encode()).decode()


def decrypt_secret(token: str) -> str | None:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken:
        return None


def otpauth_uri(secret: str, email: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name=ISSUER)


def qr_svg(uri: str) -> str:
    svg = segno.make(uri, error="m").svg_inline(
        scale=5, dark="#111111", light="#ffffff", border=2
    )
    # segno sets a fixed width and height but no viewBox, so CSS that shrinks the box (a narrow
    # card, a phone) crops the code instead of scaling it.
    size = re.match(r'<svg width="(\d+)" height="(\d+)"', svg)
    return (
        svg.replace("<svg ", f'<svg viewBox="0 0 {size[1]} {size[2]}" ', 1)
        if size
        else svg
    )


def matching_counter(secret: str, code: str, now: float | None = None) -> int | None:
    """The 30-second step the code belongs to (this one, the one before or after: one step of
    clock drift), or None. Constant-time compare."""
    code = (code or "").strip().replace(" ", "")
    if not (len(code) == 6 and code.isdigit()):
        return None
    t = time.time() if now is None else now
    totp = pyotp.TOTP(secret, interval=STEP)
    found = None
    for off in (-1, 0, 1):
        at = t + off * STEP
        if hmac.compare_digest(totp.at(at), code):
            found = int(at // STEP)
    return found


def _hash_recovery(code: str) -> str:
    norm = code.strip().lower().replace("-", "").replace(" ", "")
    return hmac.new(
        settings.jwt_secret.encode(), norm.encode(), hashlib.sha256
    ).hexdigest()


def new_recovery_codes() -> tuple[list[str], list[str]]:
    """(codes to show once, hashes to store)."""
    codes = []
    for _ in range(RECOVERY_COUNT):
        raw = "".join(secrets.choice(_ALPHABET) for _ in range(10))
        codes.append(f"{raw[:5]}-{raw[5:]}")
    return codes, [_hash_recovery(c) for c in codes]


def is_enabled(user: dict) -> bool:
    return bool((user.get("mfa") or {}).get("enabled"))


def _locked(user: dict) -> bool:
    until = (user.get("mfa") or {}).get("locked_until")
    if isinstance(until, datetime):
        if until.tzinfo is None:
            until = until.replace(tzinfo=timezone.utc)
        return until > datetime.now(timezone.utc)
    return False


async def _fail(user: dict) -> None:
    db = get_database()
    res = await db.users.find_one_and_update(
        {"_id": user["_id"]}, {"$inc": {"mfa.failures": 1}}, return_document=True
    )
    if res and int((res.get("mfa") or {}).get("failures", 0)) >= MAX_FAILURES:
        await db.users.update_one(
            {"_id": user["_id"]},
            {
                "$set": {
                    "mfa.locked_until": datetime.now(timezone.utc)
                    + timedelta(minutes=LOCK_MINUTES),
                    "mfa.failures": 0,
                }
            },
        )


async def check_code(user: dict, code: str, *, allow_recovery: bool = True) -> bool:
    """True if `code` is a fresh valid authenticator code (or an unused recovery code).
    Consumes it: the same code never works twice. Five wrong tries lock the step for 10 minutes.
    """
    db = get_database()
    m = user.get("mfa") or {}
    if not m.get("enabled") or _locked(user):
        return False
    secret = decrypt_secret(m.get("secret_enc", ""))
    ok = False
    if secret:
        counter = matching_counter(secret, code)
        if counter is not None:
            # Atomic: only the first use of a step counter wins (replay and races fail).
            res = await db.users.update_one(
                {"_id": user["_id"], "mfa.last_counter": {"$lt": counter}},
                {"$set": {"mfa.last_counter": counter, "mfa.failures": 0}},
            )
            ok = res.modified_count == 1
    if not ok and allow_recovery and len((code or "").strip().replace("-", "")) == 10:
        res = await db.users.update_one(
            {"_id": user["_id"], "mfa.recovery": _hash_recovery(code)},
            {
                "$pull": {"mfa.recovery": _hash_recovery(code)},
                "$set": {"mfa.failures": 0},
            },
        )
        ok = res.modified_count == 1
    if not ok:
        await _fail(user)
    return ok
