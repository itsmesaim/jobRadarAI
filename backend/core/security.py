"""
Security helpers: password hashing (bcrypt) + JWT encode/decode.

We use bcrypt directly rather than passlib to avoid the well-known
passlib/bcrypt version-detection warning. One less abstraction.
"""

import random
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt

from config import settings


# ── Passwords ────────────────────────────────────────────
def hash_password(password: str) -> str:
    salt = bcrypt.gensalt()
    hashed = bcrypt.hashpw(password.encode("utf-8"), salt)
    return hashed.decode("utf-8")


def verify_password(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), hashed.encode("utf-8"))
    except ValueError:
        return False


# ── JWT ──────────────────────────────────────────────────
def create_access_token(subject: str, token_version: int = 1) -> str:
    now = datetime.now(timezone.utc)
    # Jitter spreads out token expiry so tokens issued around the same time
    # (e.g. a batch of signups) don't all expire at once and stampede /auth/login.
    jitter_seconds = random.choice([10, 20, 40])
    payload = {
        "sub": subject,  # we store the user's Mongo _id here
        "typ": "access",
        "tv": int(token_version),
        "iat": now,
        "exp": now
        + timedelta(
            minutes=settings.access_token_expire_minutes, seconds=jitter_seconds
        ),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> tuple[str, int] | None:
    """Returns (user id, token_version) if valid, else None."""
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["exp"]},
        )
        # Must say it is a login token: email links are signed with the same secret.
        if payload.get("typ") != "access":
            return None
        sub = payload.get("sub")
        if not sub:
            return None
        tv = payload.get("tv", 1)
        return sub, int(tv)
    except jwt.PyJWTError:
        return None


MFA_PENDING_MINUTES = 5


def create_mfa_pending_token(user_id: str, token_version: int = 1) -> str:
    """Proof that the password step passed. Good only for POST /auth/mfa/verify: its type is not
    "access", so decode_access_token (and so every other route) rejects it."""
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user_id,
        "typ": "mfa_pending",
        "tv": int(token_version),
        "iat": now,
        "exp": now + timedelta(minutes=MFA_PENDING_MINUTES),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_mfa_pending_token(token: str) -> tuple[str, int] | None:
    try:
        payload = jwt.decode(
            token, settings.jwt_secret, algorithms=[settings.jwt_algorithm]
        )
        if payload.get("typ") != "mfa_pending" or not payload.get("sub"):
            return None
        return payload["sub"], int(payload.get("tv", 1))
    except jwt.PyJWTError:
        return None


def is_weak_jwt_secret(secret: str) -> bool:
    s = (secret or "").strip()
    if not s or s == "change-me-in-production":
        return True
    return len(s) < 48


def create_password_reset_token(user_id: str, token_version: int = 1) -> str:
    """tv = the user's token_version now. Any password change bumps it, so a
    used (or superseded) reset link stops working instead of living until exp."""
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user_id,
        "typ": "pwd_reset",
        "tv": int(token_version),
        "iat": now,
        "exp": now + timedelta(minutes=settings.password_reset_expire_minutes),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_password_reset_token(token: str) -> tuple[str, int] | None:
    """Returns (user id, token_version) if token is a valid password-reset JWT."""
    try:
        payload = jwt.decode(
            token, settings.jwt_secret, algorithms=[settings.jwt_algorithm]
        )
        if payload.get("typ") != "pwd_reset" or not payload.get("sub"):
            return None
        return payload["sub"], int(payload.get("tv", 1))
    except jwt.PyJWTError:
        return None
