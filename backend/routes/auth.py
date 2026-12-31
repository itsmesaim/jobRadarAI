"""
Auth routes: /auth/register, /auth/login, /auth/me

register & login both return a JWT so the frontend can store it and
immediately start making authenticated calls.
"""

import pyotp
from datetime import datetime, timezone

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Request,
    status,
)

from core.rate_limit import enforce_rate_limit
from core.security import (
    create_access_token,
    create_mfa_pending_token,
    create_password_reset_token,
    decode_mfa_pending_token,
    decode_password_reset_token,
    hash_password,
    verify_password,
)
from database import get_database
from deps import get_current_user, is_admin_user
from pydantic import BaseModel
from services import mfa
from models.user import (
    ChangePasswordRequest,
    ForgotPasswordRequest,
    MessageResponse,
    ResetPasswordRequest,
    Token,
    UserLogin,
    UserPublic,
    UserRegister,
)
from config import settings
from services.email import (
    send_password_reset_email,
    smtp_configured,
    smtp_missing_reason,
)
from services.limits import get_user_usage
from services.user_time import is_timezone

router = APIRouter(prefix="/auth", tags=["auth"])

_NO_USER_HASH = hash_password("no account has this password")


@router.post("/register", response_model=Token, status_code=status.HTTP_201_CREATED)
async def register(payload: UserRegister, request: Request):
    enforce_rate_limit(request, "register")
    db = get_database()

    existing = await db.users.find_one({"email": payload.email.lower()})
    # The admin account is made on the server (scripts/create_admin.py): whoever signs up
    # with that address proves nothing. Same answer as a taken address.
    if existing or is_admin_user({"email": payload.email}):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Unable to create an account with these details. "
                "If you already have an account, use Forgot password on the login page."
            ),
        )

    doc = {
        "name": payload.name,
        "email": payload.email.lower(),
        "password_hash": hash_password(payload.password),
        "token_version": 1,
        "created_at": datetime.now(timezone.utc),
        "privacy_accepted_at": datetime.now(timezone.utc),
    }
    # Known before the first action, so the first day ends at the user's own midnight.
    if is_timezone(payload.timezone):
        doc["timezone"] = payload.timezone
    result = await db.users.insert_one(doc)

    token = create_access_token(str(result.inserted_id), token_version=1)
    return Token(access_token=token)


@router.post("/login", response_model=Token)
async def login(payload: UserLogin, request: Request):
    enforce_rate_limit(request, "login")
    db = get_database()

    user = await db.users.find_one({"email": payload.email.lower()})
    # An unknown email is checked against a dummy hash, so it takes as long as a known one.
    right = verify_password(
        payload.password, user["password_hash"] if user else _NO_USER_HASH
    )
    if not user or not right:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    if user.get("suspended"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account has been paused by an admin.",
        )

    now = datetime.now(timezone.utc)
    await db.users.update_one(
        {"_id": user["_id"]},
        {"$set": {"last_active_at": now, "last_login_at": now}},
    )

    token_version = int(user.get("token_version", 1) or 1)
    if mfa.is_enabled(user):
        # Password is right, but no session yet: only a short-lived token that works for the code step.
        return Token(
            mfa_required=True,
            mfa_token=create_mfa_pending_token(
                str(user["_id"]), token_version=token_version
            ),
        )
    token = create_access_token(str(user["_id"]), token_version=token_version)
    return Token(access_token=token)


# ── Two-step sign-in (authenticator app) ─────────────────────────────────────
_BAD_CODE = "That code did not work. Check the code and try again."
_LOCKED = "Too many tries. Wait a few minutes and try again."


class MfaVerifyBody(BaseModel):
    mfa_token: str
    code: str


class MfaCodeBody(BaseModel):
    code: str


class MfaDisableBody(BaseModel):
    password: str
    code: str


def _mfa_ready():
    if not mfa.is_configured():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Two-step sign-in is not set up on this server yet (MFA_ENCRYPTION_KEY is missing).",
        )


async def _bump_and_token(user: dict, extra: dict) -> str:
    """Turning MFA on or off changes the account's security: sign out every other session."""
    db = get_database()
    version = int(user.get("token_version", 1) or 1) + 1
    await db.users.update_one(
        {"_id": user["_id"]}, {"$set": {**extra, "token_version": version}}
    )
    return create_access_token(str(user["_id"]), token_version=version)


@router.post("/mfa/verify", response_model=Token)
async def mfa_verify(payload: MfaVerifyBody, request: Request):
    """Second step of sign-in. Rate limited per IP and per user; the answer for any failure is
    the same, so it says nothing about whether an account exists."""
    enforce_rate_limit(request, "mfa_verify")
    decoded = decode_mfa_pending_token(payload.mfa_token)
    if not decoded:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=_BAD_CODE)
    user_id, tv = decoded
    enforce_rate_limit(request, "mfa_user", ident=f"verify:{user_id}")
    from bson import ObjectId

    try:
        user = await get_database().users.find_one({"_id": ObjectId(user_id)})
    except Exception:
        user = None
    if user and mfa.is_enabled(user) and mfa._locked(user):
        # Only someone who already knows the password holds this token, so saying "locked" reveals nothing.
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=_LOCKED
        )
    if (
        not user
        or user.get("suspended")
        or int(user.get("token_version", 1) or 1) != tv
        or not mfa.is_enabled(user)
        or not await mfa.check_code(user, payload.code)
    ):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=_BAD_CODE)
    now = datetime.now(timezone.utc)
    await get_database().users.update_one(
        {"_id": user["_id"]}, {"$set": {"last_active_at": now, "last_login_at": now}}
    )
    return Token(access_token=create_access_token(str(user["_id"]), token_version=tv))


@router.get("/mfa/status")
async def mfa_status(user=Depends(get_current_user)):
    m = user.get("mfa") or {}
    return {
        "enabled": bool(m.get("enabled")),
        "recovery_left": len(m.get("recovery") or []),
        "required": is_admin_user(user),
        "available": mfa.is_configured(),
    }


@router.post("/mfa/setup/start")
async def mfa_setup_start(request: Request, user=Depends(get_current_user)):
    """Makes a new secret and returns it ONCE (QR and text). MFA stays off until /setup/confirm."""
    enforce_rate_limit(request, "mfa_user", ident=f"setup:{user['_id']}")
    _mfa_ready()
    if mfa.is_enabled(user):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Two-step sign-in is already on.",
        )
    secret = pyotp.random_base32()
    await get_database().users.update_one(
        {"_id": user["_id"]},
        {
            "$set": {
                "mfa_pending": {
                    "secret_enc": mfa.encrypt_secret(secret),
                    "at": datetime.now(timezone.utc),
                }
            }
        },
    )
    uri = mfa.otpauth_uri(secret, user.get("email", ""))
    return {"secret": secret, "otpauth_uri": uri, "qr_svg": mfa.qr_svg(uri)}


@router.post("/mfa/setup/confirm")
async def mfa_setup_confirm(
    payload: MfaCodeBody, request: Request, user=Depends(get_current_user)
):
    enforce_rate_limit(request, "mfa_user", ident=f"setup:{user['_id']}")
    _mfa_ready()
    if mfa.is_enabled(user):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Two-step sign-in is already on.",
        )
    pending = user.get("mfa_pending") or {}
    secret = mfa.decrypt_secret(pending.get("secret_enc", "")) if pending else None
    counter = mfa.matching_counter(secret, payload.code) if secret else None
    if counter is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=_BAD_CODE)
    codes, hashes = mfa.new_recovery_codes()
    token = await _bump_and_token(
        user,
        {
            "mfa": {
                "enabled": True,
                "secret_enc": pending["secret_enc"],
                "last_counter": counter,
                "recovery": hashes,
                "failures": 0,
                "enabled_at": datetime.now(timezone.utc),
            },
        },
    )
    await get_database().users.update_one(
        {"_id": user["_id"]}, {"$unset": {"mfa_pending": ""}}
    )
    return {"recovery_codes": codes, "access_token": token}


async def _own_code_or_fail(
    user: dict, code: str, request: Request, *, allow_recovery: bool
) -> None:
    enforce_rate_limit(request, "mfa_user", ident=f"code:{user['_id']}")
    if not mfa.is_enabled(user):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Two-step sign-in is not on.",
        )
    if mfa._locked(user):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=_LOCKED
        )
    if not await mfa.check_code(user, code, allow_recovery=allow_recovery):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=_BAD_CODE)


@router.post("/mfa/recovery/regenerate")
async def mfa_regenerate(
    payload: MfaCodeBody, request: Request, user=Depends(get_current_user)
):
    """New recovery codes (the old ones stop working). Needs a current authenticator code."""
    await _own_code_or_fail(user, payload.code, request, allow_recovery=False)
    codes, hashes = mfa.new_recovery_codes()
    await get_database().users.update_one(
        {"_id": user["_id"]}, {"$set": {"mfa.recovery": hashes}}
    )
    return {"recovery_codes": codes}


@router.post("/mfa/disable")
async def mfa_disable(
    payload: MfaDisableBody, request: Request, user=Depends(get_current_user)
):
    if is_admin_user(user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin accounts must keep two-step sign-in on.",
        )
    enforce_rate_limit(request, "mfa_user", ident=f"code:{user['_id']}")
    if not verify_password(payload.password, user["password_hash"]):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Password is incorrect."
        )
    await _own_code_or_fail(user, payload.code, request, allow_recovery=True)
    token = await _bump_and_token(user, {})
    await get_database().users.update_one(
        {"_id": user["_id"]}, {"$unset": {"mfa": "", "mfa_pending": ""}}
    )
    return {"access_token": token}


def _send_reset_link(user_id: str, email: str, reset_url: str) -> None:
    """Runs after the answer, in a worker thread: a slow mail server holds nobody up, and a
    known email answers as fast as an unknown one."""
    if smtp_configured():
        try:
            send_password_reset_email(to_email=email, reset_url=reset_url)
            print(f"[auth] Password reset email sent to user {user_id}")
        except Exception as exc:
            print(
                f"[auth] Failed to send reset email to user {user_id}: {type(exc).__name__}"
            )
            if settings.debug:
                print(f"[auth] Password reset link for user {user_id}: {reset_url}")
    elif settings.debug:
        reason = smtp_missing_reason() or "unknown"
        print(
            f"[auth] SMTP not configured ({reason}) - "
            f"password reset link for user {user_id}: {reset_url}"
        )


@router.post("/forgot-password", response_model=MessageResponse)
async def forgot_password(
    payload: ForgotPasswordRequest, request: Request, background: BackgroundTasks
):
    enforce_rate_limit(request, "forgot_password")
    """
    Request a password reset link. Always returns the same message (no email enumeration).
    Sends email when SMTP is configured; logs link in DEBUG when not.
    """
    db = get_database()
    email = payload.email.lower()
    user = await db.users.find_one({"email": email})

    if user:
        token = create_password_reset_token(
            str(user["_id"]), int(user.get("token_version", 1) or 1)
        )
        reset_url = f"{settings.frontend_url.rstrip('/')}/reset-password?token={token}"
        background.add_task(_send_reset_link, str(user["_id"]), email, reset_url)

    return MessageResponse(
        message=(
            "If an account exists for that email, we sent password reset instructions. "
            "Check your inbox (link expires in "
            f"{settings.password_reset_expire_minutes} minutes)."
        )
    )


@router.post("/reset-password", response_model=MessageResponse)
async def reset_password(payload: ResetPasswordRequest):
    decoded = decode_password_reset_token(payload.token)
    if not decoded:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired reset link. Request a new one.",
        )

    db = get_database()
    from bson import ObjectId

    user_id, link_version = decoded
    try:
        oid = ObjectId(user_id)
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired reset link. Request a new one.",
        )

    user_doc = await db.users.find_one({"_id": oid}, {"token_version": 1})
    # Version mismatch = link already used, or password changed since it was sent.
    if not user_doc or int(user_doc.get("token_version", 1) or 1) != link_version:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired reset link. Request a new one.",
        )

    current_version = int(user_doc.get("token_version", 1) or 1)
    await db.users.update_one(
        {"_id": oid},
        {
            "$set": {
                "password_hash": hash_password(payload.new_password),
                "token_version": current_version + 1,
            }
        },
    )

    return MessageResponse(message="Password updated. You can sign in now.")


@router.post("/change-password", response_model=MessageResponse)
async def change_password(
    payload: ChangePasswordRequest, user=Depends(get_current_user)
):
    if not verify_password(payload.current_password, user["password_hash"]):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect.",
        )
    if payload.current_password == payload.new_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="New password must be different from the current password.",
        )

    db = get_database()
    from bson import ObjectId

    current_version = int(user.get("token_version", 1) or 1)
    await db.users.update_one(
        {"_id": ObjectId(user["_id"])},
        {
            "$set": {
                "password_hash": hash_password(payload.new_password),
                "token_version": current_version + 1,
            }
        },
    )
    return MessageResponse(
        message="Password changed successfully. Other sessions have been signed out."
    )


@router.get("/me", response_model=UserPublic)
async def me(user=Depends(get_current_user)):
    email = user.get("email", "")
    admin_email = (settings.admin_email or "").strip().lower()
    is_admin = bool(admin_email) and email.strip().lower() == admin_email
    admin_base = None
    if is_admin and settings.admin_secret_path:
        admin_base = f"/{settings.admin_secret_path.strip('/')}"

    # For admin, also include basic usage summary
    usage_info = {}
    if is_admin:
        try:
            usage = await get_user_usage(str(user["_id"]))
            usage_info = {"usage": usage}
        except Exception:
            pass

    return UserPublic(
        id=str(user["_id"]),
        name=user["name"],
        email=email,
        created_at=user["created_at"],
        isAdmin=is_admin,
        adminBasePath=admin_base,
        mfaEnabled=mfa.is_enabled(user),
        mfaRequired=is_admin,
        **usage_info,
    )
