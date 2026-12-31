"""
Admin routes - heavily obfuscated path for security.

Access via secret prefix defined in .env (ADMIN_SECRET_PATH).
Only the admin email can access.
Regular users can never discover this.

The prefix comes from .env - do not hardcode real value in code.
Example final URL (whatever you set in .env): /k9x7p2mQvL4r/users
"""

import asyncio
import re
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from typing import Literal

from bson import ObjectId
from pymongo.errors import DuplicateKeyError
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Query,
    status as http_status,
)
from pydantic import BaseModel, Field, field_validator, model_validator

from database import get_database
from services.erasure import erase_user_data
from deps import get_current_user
from config import settings
from services.ai_usage import get_platform_ai_summary
from services.email import (
    send_admin_message_email,
    send_model_granted_email,
    smtp_configured,
)
from services.job_age import cleanup_keeps
from services.limits import admin_list_users, admin_update_user_limits, get_user_usage
from services.ai_models import (
    probe_model,
    ASSIGNED_FIELD,
    PURPOSE_USER_FIELDS,
    create_model,
    delete_model,
    list_models,
    update_model,
)


class JobCleanupRequest(BaseModel):
    user_id: str
    filter_type: Literal[
        "all",
        "old",
        "unrated",
        "low_score",
        "below_score",
        "by_status",
        "auto_rejected",
    ]
    older_than_days: int | None = None  # used when filter_type == "old"
    max_score: int | None = None  # used when filter_type == "low_score"
    min_score: int | None = None  # used when filter_type == "below_score"
    statuses: list[str] | None = None  # used when filter_type == "by_status"
    dry_run: bool = True  # True = preview only, no deletion


class UserSuspendUpdate(BaseModel):
    suspended: bool
    reason: str | None = None


class UserModelOverride(BaseModel):
    provider: str  # e.g. "openai" - not restricted to the self-service catalog
    model: str  # exact model name for that provider
    purpose: Literal["rating", "apply_pack", "cv_parsing"] = "rating"


class AiModelCreate(BaseModel):
    provider: str
    model: str
    label: str = ""
    purpose: Literal["rating", "job_chat", "apply_pack", "cv_parsing"] = "rating"


class AiModelUpdate(BaseModel):
    provider: str | None = None
    model: str | None = None
    label: str | None = None
    active: bool | None = None
    is_default: bool | None = None
    is_backup: bool | None = None


class UserAccessUpdate(BaseModel):
    search_limit: int | None = None
    rating_limit: int | None = None
    daily_token_limit: int | None = None
    monthly_token_limit: int | None = None
    notes: str | None = None
    full_access: bool | None = None
    full_access_duration_hours: int | None = None
    reset_limits: bool = False  # back to the normal free tier: drop the private limits

    @field_validator("daily_token_limit", "monthly_token_limit")
    @classmethod
    def _not_empty(cls, v):
        # Runs only when the field was sent. Unlimited is only given as full access.
        if v is None or v < 1:
            raise ValueError("Enter at least 1 credit. Use full access for no limit.")
        return v


class CreditTopup(BaseModel):
    credits: int  # 1 credit = settings.credit_tokens tokens
    months: int | None = None  # None = lifetime, else valid for N x 30 days
    paid_usd: float | None = (
        None  # what the user paid for these credits (blank = a gift)
    )
    note: str = ""
    key: str | None = Field(None, min_length=8, max_length=64)  # one per filled-in form

    def values(self) -> dict:
        """What a retry with the same key must repeat."""
        return self.model_dump(include={"credits", "months", "paid_usd"})


# These routes are included with a secret prefix in main.py
router = APIRouter(tags=["admin (secret path)"])


async def _audit(admin: dict, action: str, detail: str) -> None:
    """Record an admin action so there is a trail of who changed what."""
    await get_database().admin_log.insert_one(
        {
            "at": datetime.now(timezone.utc),
            "admin": admin.get("email"),
            "action": action,
            "detail": detail,
        }
    )


def _is_admin_email(email) -> bool:
    admin_email = (settings.admin_email or "").strip().lower()
    return bool(admin_email) and (email or "").strip().lower() == admin_email


def _require_admin(user: dict):
    admin_email = (settings.admin_email or "").strip().lower()
    user_email = (user.get("email") or "").strip().lower()
    if not admin_email or user_email != admin_email:
        raise HTTPException(
            status_code=http_status.HTTP_403_FORBIDDEN, detail="Admin access only."
        )


@router.get("/ai-models")
async def list_all_ai_models(
    purpose: Literal["rating", "job_chat", "apply_pack", "cv_parsing"] = "rating",
    user=Depends(get_current_user),
):
    _require_admin(user)
    from services import ai_credits

    models = await list_models(purpose)
    for m in models:
        p = await ai_credits.get_price(m["provider"], m["model"])
        m["price"] = (
            {
                "priced": True,
                "input_per_m": p["input_per_m"],
                "output_per_m": p["output_per_m"],
                "cached_input_per_m": p.get("cached_input_per_m"),
                "effective_from": p.get("effective_from"),
            }
            if p
            else {"priced": False}
        )
    return {"models": models}


@router.get("/model-health")
async def model_health(refresh: bool = False, user=Depends(get_current_user)):
    """Default-model probe results from startup (or a fresh one with ?refresh=true)."""
    _require_admin(user)
    from services import model_health as mh

    if refresh or not mh.HEALTH["checked_at"]:
        await mh.check_default_models()
    return await mh.current()


class AiModelTest(BaseModel):
    provider: str
    model: str


@router.post("/ai-models/test")
async def test_ai_model(payload: AiModelTest, user=Depends(get_current_user)):
    """One tiny call with no user data: {ok, error}. Raw error goes to logs."""
    _require_admin(user)
    return await probe_model(payload.provider.strip(), payload.model.strip())


_KEEP_A_DEFAULT = (
    "This is the default model. Choose another default first, then switch it off or "
    "remove it."
)


async def _require_price(provider: str, model: str) -> None:
    """A model users can pick must have a price, so its credits match its real cost."""
    from services import ai_credits
    from services.llm import normalize_provider

    p = normalize_provider(provider) or provider
    if not await ai_credits.get_price(p, model):
        raise HTTPException(
            status_code=422,
            detail=(
                f"{p}/{model} has no price yet. Set its price in Billing first, "
                "so its credits are charged at its real cost."
            ),
        )


@router.post("/ai-models")
async def add_ai_model(payload: AiModelCreate, user=Depends(get_current_user)):
    _require_admin(user)
    await _require_price(payload.provider.strip(), payload.model.strip())
    probe = await probe_model(payload.provider.strip(), payload.model.strip())
    if not probe["ok"]:
        raise HTTPException(
            status_code=422, detail=f"Model test failed, not added: {probe['error']}"
        )
    try:
        created = await create_model(
            payload.provider.strip(),
            payload.model.strip(),
            payload.label.strip(),
            payload.purpose,
        )
        await _audit(
            user,
            "ai_model_add",
            f"{payload.provider.strip()}/{payload.model.strip()} ({payload.purpose})",
        )
        return created
    except Exception as e:
        raise HTTPException(
            status_code=400, detail=f"Could not add model (duplicate?): {e}"
        )


@router.patch("/ai-models/{catalog_id}")
async def edit_ai_model(
    catalog_id: str, payload: AiModelUpdate, user=Depends(get_current_user)
):
    _require_admin(user)
    from services.llm import normalize_provider, provider_api_key

    try:
        oid = ObjectId(catalog_id)
    except Exception:
        raise HTTPException(status_code=404, detail="Model not found.")
    current = await get_database().rating_models.find_one({"_id": oid})
    if not current:
        raise HTTPException(status_code=404, detail="Model not found.")
    fields = payload.model_dump(exclude_unset=True)
    for k in ("provider", "model", "label"):
        if isinstance(fields.get(k), str):
            fields[k] = fields[k].strip()
            if k != "label" and not fields[k]:
                raise HTTPException(status_code=422, detail=f"{k} cannot be empty.")
    new_provider = normalize_provider(fields.get("provider") or current["provider"])
    new_model = fields.get("model") or current["model"]
    if (new_provider, new_model) != (current["provider"], current["model"]):
        probe = await probe_model(new_provider, new_model)
        if not probe["ok"]:
            raise HTTPException(
                status_code=422,
                detail=f"Model test failed, not changed: {probe['error']}",
            )
    # Enabling in any way (active, default or backup) needs a price. Switching a model
    # off is always allowed.
    renamed_while_on = (new_provider, new_model) != (
        current["provider"],
        current["model"],
    ) and current.get("active", True)
    if (
        fields.get("active")
        or fields.get("is_default")
        or fields.get("is_backup")
        or renamed_while_on
    ):
        await _require_price(new_provider, new_model)
    if current.get("is_default") and fields.get("active") is False:
        raise HTTPException(status_code=422, detail=_KEEP_A_DEFAULT)
    if fields.get("is_default") and not fields.get(
        "active", current.get("active", True)
    ):
        raise HTTPException(
            status_code=422,
            detail="This model is switched off. Switch it on before making it the default.",
        )
    if fields.get("is_default") and not provider_api_key(new_provider):
        raise HTTPException(
            status_code=422,
            detail="No key in .env for this provider, so it cannot be the default.",
        )
    if fields.get("is_backup"):
        default = await get_database().rating_models.find_one(
            {"purpose": current["purpose"], "is_default": True}
        )
        if not default or default["_id"] == oid:
            raise HTTPException(
                status_code=422, detail="Set a different default model first."
            )
        if normalize_provider(default["provider"]) != new_provider:
            raise HTTPException(
                status_code=422,
                detail="The backup must be from the same provider as the default.",
            )
    try:
        updated = await update_model(catalog_id, **fields)
    except Exception as e:
        raise HTTPException(
            status_code=400, detail=f"Could not change model (duplicate?): {e}"
        )
    await _audit(
        user,
        "ai_model_edit",
        f"{current['purpose']} {new_provider}/{new_model}: {sorted(fields)}",
    )
    return updated


class ProviderToggle(BaseModel):
    enabled: bool


class ProviderThrottle(BaseModel):
    min_interval_ms: int


class ProviderNote(BaseModel):
    note: str = ""


@router.get("/ai-providers")
async def list_ai_providers(user=Depends(get_current_user)):
    """has_key is a yes/no only. A key is never returned."""
    _require_admin(user)
    from services.ai_models import provider_status

    return {"providers": await provider_status()}


@router.patch("/ai-providers/{provider}")
async def toggle_ai_provider(
    provider: str, payload: ProviderToggle, user=Depends(get_current_user)
):
    _require_admin(user)
    from services.ai_models import set_provider_enabled

    try:
        out = await set_provider_enabled(provider, payload.enabled)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    await _audit(
        user, "ai_provider_toggle", f"{out['provider']} enabled={out['enabled']}"
    )
    return out


@router.put("/ai-providers/{provider}/note")
async def set_ai_provider_note(
    provider: str, payload: ProviderNote, user=Depends(get_current_user)
):
    """Short data note users see next to this provider's models (empty = none)."""
    _require_admin(user)
    from services.ai_models import set_provider_note

    try:
        out = await set_provider_note(provider, payload.note)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    await _audit(user, "ai_provider_note", out["provider"])
    return out


@router.put("/ai-providers/{provider}/throttle")
async def set_ai_provider_throttle(
    provider: str, payload: ProviderThrottle, user=Depends(get_current_user)
):
    """Minimum gap between calls to this provider, in ms (0 = off). For tiers with a requests-per-second cap."""
    _require_admin(user)
    from services.ai_models import PROVIDERS
    from services.llm import normalize_provider
    from services.provider_throttle import set_interval_ms

    p = normalize_provider(provider)
    if p not in PROVIDERS:
        raise HTTPException(status_code=422, detail="Unknown provider.")
    try:
        ms = await set_interval_ms(p, payload.min_interval_ms)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    await _audit(user, "ai_provider_throttle", f"{p} {ms}ms")
    return {"provider": p, "min_interval_ms": ms}


@router.delete("/ai-models/{catalog_id}")
async def remove_ai_model(catalog_id: str, user=Depends(get_current_user)):
    _require_admin(user)
    row = await get_database().rating_models.find_one({"_id": ObjectId(catalog_id)})
    if row and row.get("is_default"):
        raise HTTPException(status_code=422, detail=_KEEP_A_DEFAULT)
    deleted = await delete_model(catalog_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Model not found.")
    await _audit(user, "ai_model_remove", catalog_id)
    return {"deleted": True}


@router.get("/users")
async def list_all_users(
    page: int = 1, limit: int = 50, user=Depends(get_current_user)
):
    _require_admin(user)
    return await admin_list_users(page=page, limit=limit)


@router.get("/users/{user_id}")
async def get_user_details(user_id: str, user=Depends(get_current_user)):
    _require_admin(user)
    usage = await get_user_usage(user_id)
    if not usage:
        raise HTTPException(status_code=404, detail="User not found")
    return usage


@router.patch("/users/{user_id}/access")
async def update_user_access(
    user_id: str, payload: UserAccessUpdate, user=Depends(get_current_user)
):
    """
    Admin manually grants/revokes access after payment or for testing.
    - full_access=true : permanent full
    - full_access_duration_hours=12 or 24 : temporary full access for free users
    """
    _require_admin(user)
    result = await admin_update_user_limits(
        user_id=user_id, **payload.model_dump(exclude_unset=True)
    )
    await _audit(
        user, "user_access", f"{user_id}: {payload.model_dump(exclude_unset=True)}"
    )
    return result


_CUT_OFF = (
    "This grant is still being saved, or it was cut off. Check the user's balance first. "
    "If the credits are missing, reload this page and send it again."
)


async def _claim(key: str, sent: dict) -> dict | None:
    """Claim a form's key. None the first time, else what is stored about it. A form that was
    sent before with other values is refused: the first ones may be saved already."""
    grants = get_database().credit_grants
    try:
        await grants.insert_one({"_id": key, "added": False, "sent": sent})
        return None
    except DuplicateKeyError:
        before = await grants.find_one({"_id": key})
        if not before:
            raise HTTPException(status_code=409, detail=_CUT_OFF)
        if before.get("sent") != sent:
            raise HTTPException(
                status_code=409,
                detail="This form was already sent with other values. Check the user first, "
                "then reload this page to send a new one.",
            )
        return before


async def _added(key: str) -> None:
    await get_database().credit_grants.update_one(
        {"_id": key}, {"$set": {"added": True}}
    )


async def _forget(key: str) -> None:
    """Nothing was changed, so the same form may be sent again."""
    await get_database().credit_grants.delete_one({"_id": key})


async def _payment(what: str, *payment) -> bool:
    """Record a payment once. True when this call wrote it."""
    from services import earnings

    try:
        return await earnings.record_payment(*payment)
    except Exception as exc:
        print(f"[admin] payment not recorded: {exc}")
        raise HTTPException(
            status_code=500,
            detail=f"{what} saved, but the payment was not recorded. "
            "Press the button again to record it. Nothing is added twice.",
        ) from exc


@router.post("/users/{user_id}/credits")
async def add_user_credits(
    user_id: str, payload: CreditTopup, user=Depends(get_current_user)
):
    """Recharge: add credits that are spent only after the free daily/monthly
    allowance runs out. Lifetime (months omitted) or valid for N months."""
    _require_admin(user)
    if not ObjectId.is_valid(user_id):
        raise HTTPException(status_code=404, detail="User not found.")
    if payload.credits <= 0 or payload.credits > 10_000_000:
        raise HTTPException(status_code=422, detail="Credits must be 1 to 10,000,000.")
    if payload.months is not None and not (1 <= payload.months <= 120):
        raise HTTPException(status_code=422, detail="Months must be 1 to 120.")
    from services.limits import add_topup, topup_has

    if payload.paid_usd is not None and not (0 <= payload.paid_usd <= 1_000_000):
        raise HTTPException(
            status_code=422, detail="Amount paid must be 0 to 1,000,000."
        )
    if not await get_database().users.find_one({"_id": ObjectId(user_id)}, {"_id": 1}):
        raise HTTPException(status_code=404, detail="User not found.")
    once = f"topup:{user_id}:{payload.key or uuid4().hex}"
    before = await _claim(once, payload.values())
    if not before:
        try:
            await add_topup(
                user_id, payload.credits * settings.credit_tokens, payload.months, once
            )
        except Exception:
            # The error may have come after the credits: then they stay, and so does the key.
            if not await topup_has(user_id, once):
                await _forget(once)
                raise
    elif not before["added"] and not await topup_has(user_id, once):
        raise HTTPException(status_code=409, detail=_CUT_OFF)
    await _added(once)
    paid = payload.paid_usd and await _payment(
        "The credits are",
        user_id,
        payload.paid_usd,
        payload.credits,
        payload.note,
        user.get("email", ""),
        once,
    )
    if paid or not before:
        await _audit(
            user,
            "credits_recharge",
            f"{payload.credits} credits for {user_id}"
            + (
                f", paid ${payload.paid_usd:.2f}"
                if payload.paid_usd
                else ", no payment"
            )
            + (f", {payload.months} months" if payload.months else ", lifetime"),
        )
    return await get_user_usage(user_id)


@router.patch("/users/{user_id}/suspend")
async def suspend_user(
    user_id: str, payload: UserSuspendUpdate, user=Depends(get_current_user)
):
    """Pause (or reactivate) a specific user: blocks login, all API calls,
    and auto-crawl/rating for them until un-suspended. Does not delete data."""
    _require_admin(user)
    db = get_database()
    if not ObjectId.is_valid(user_id):
        raise HTTPException(status_code=404, detail="User not found.")
    if str(user["_id"]) == user_id:
        raise HTTPException(status_code=400, detail="You cannot suspend yourself.")

    target = await db.users.find_one(
        {"_id": ObjectId(user_id)}, {"email": 1, "token_version": 1}
    )
    if not target:
        raise HTTPException(status_code=404, detail="User not found.")

    update: dict = {"suspended": payload.suspended}
    if payload.suspended:
        update["suspended_at"] = datetime.now(timezone.utc)
        update["suspended_reason"] = payload.reason or ""
        # Suspending should also kill any live session immediately.
        update["token_version"] = int(target.get("token_version", 1) or 1) + 1
    else:
        update["suspended_reason"] = ""

    await db.users.update_one({"_id": ObjectId(user_id)}, {"$set": update})
    await _audit(
        user,
        "user_suspend" if payload.suspended else "user_reactivate",
        f"{target.get('email')}: {payload.reason or ''}".strip(": "),
    )
    print(
        f"[admin] {'Suspended' if payload.suspended else 'Reactivated'} "
        f"user={target.get('_id')} reason={payload.reason!r}"
    )
    return {"user_id": user_id, "email": target.get("email"), **update}


@router.patch("/users/{user_id}/model")
async def override_user_model(
    user_id: str, payload: UserModelOverride, user=Depends(get_current_user)
):
    """Grant a user a provider/model outside the self-service catalog, for
    any purpose (rating, apply pack, or CV-parsing) - for one-off requests."""
    _require_admin(user)
    db = get_database()

    target = await db.users.find_one(
        {"_id": ObjectId(user_id)}, {"email": 1, "name": 1}
    )
    if not target:
        raise HTTPException(status_code=404, detail="User not found.")

    provider_field, model_field, request_field = PURPOSE_USER_FIELDS[payload.purpose]

    await db.users.update_one(
        {"_id": ObjectId(user_id)},
        {
            "$set": {
                provider_field: payload.provider,
                model_field: payload.model,
                ASSIGNED_FIELD[payload.purpose]: True,
            },
            "$unset": {request_field: ""},
        },
    )
    await _audit(
        user,
        "user_model",
        f"{target.get('email')}: {payload.purpose} {payload.provider}/{payload.model}",
    )
    print(
        f"[admin] Set custom {payload.purpose} model for user={target.get('_id')}: "
        f"{payload.provider}/{payload.model}"
    )

    if target.get("email") and smtp_configured():
        try:
            await asyncio.to_thread(
                send_model_granted_email,
                to_email=target["email"],
                user_name=target.get("name") or "there",
                provider=payload.provider,
                model=payload.model,
                purpose=payload.purpose,
            )
        except Exception as e:
            print(
                f"[admin] Failed to email user about granted model: {type(e).__name__}"
            )

    return {
        "user_id": user_id,
        "email": target.get("email"),
        "provider": payload.provider,
        "model": payload.model,
        "purpose": payload.purpose,
    }


@router.delete("/users/{user_id}/model-request")
async def dismiss_model_request(
    user_id: str,
    purpose: Literal["rating", "apply_pack", "cv_parsing"],
    user=Depends(get_current_user),
):
    """Close a user's request for a model without giving it. The user gets no mail."""
    _require_admin(user)
    if not ObjectId.is_valid(user_id):
        raise HTTPException(status_code=404, detail="User not found.")
    target = await get_database().users.find_one_and_update(
        {"_id": ObjectId(user_id)}, {"$unset": {PURPOSE_USER_FIELDS[purpose][2]: ""}}
    )
    if not target:
        raise HTTPException(status_code=404, detail="User not found.")
    await _audit(user, "user_model_dismiss", f"{target.get('email')}: {purpose}")
    return {"message": "Request closed."}


@router.delete("/users/{user_id}")
async def delete_user(user_id: str, user=Depends(get_current_user)):
    """Permanently delete a user account and all their crawled jobs."""
    _require_admin(user)
    db = get_database()
    if not ObjectId.is_valid(user_id):
        raise HTTPException(status_code=404, detail="User not found.")

    target = await db.users.find_one({"_id": ObjectId(user_id)}, {"email": 1})
    if not target:
        raise HTTPException(status_code=404, detail="User not found.")

    if str(user["_id"]) == user_id or _is_admin_email(target.get("email")):
        raise HTTPException(
            status_code=400, detail="The admin account cannot be deleted here."
        )
    gone = await erase_user_data(db, user_id)
    await _audit(user, "delete_user", f"{user_id}: {gone}")
    print(f"[admin] Deleted user={user_id}: {gone}")
    return {"deleted_user": target.get("email"), "deleted_jobs": gone["jobs"]}


@router.get("/usage/{user_id}")
async def get_raw_usage(user_id: str, user=Depends(get_current_user)):
    _require_admin(user)
    return await get_user_usage(user_id)


@router.get("/ai-summary")
async def get_ai_platform_summary(user=Depends(get_current_user)):
    """Platform-wide AI token usage and estimated budget remaining."""
    _require_admin(user)
    return await get_platform_ai_summary()


@router.post("/jobs/cleanup")
async def cleanup_user_jobs(payload: JobCleanupRequest, user=Depends(get_current_user)):
    """
    Delete (or preview) jobs for a specific user.

    Always scoped to crawled_by == user_id - never touches another user's documents.
    Use dry_run=true first to see the count, then dry_run=false to execute.
    """
    _require_admin(user)
    db = get_database()
    uid = payload.user_id

    # Validate user exists
    target = await db.users.find_one({"_id": ObjectId(uid)}, {"email": 1})
    if not target:
        raise HTTPException(status_code=404, detail="User not found.")

    # Base filter - always locked to this user's documents
    query: dict = {"crawled_by": uid}

    if payload.filter_type == "old":
        days = max(1, payload.older_than_days or 30)
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        query["crawled_at"] = {"$lt": cutoff}

    elif payload.filter_type == "unrated":
        query[f"ratings.{uid}"] = {"$exists": False}

    elif payload.filter_type == "low_score":
        threshold = payload.max_score if payload.max_score is not None else 3
        query[f"ratings.{uid}.score"] = {"$lte": threshold}

    elif payload.filter_type == "below_score":
        # Score 0 (failed/thin JD) and any rating strictly below min_score (default 6).
        cutoff = payload.min_score if payload.min_score is not None else 6
        cutoff = max(1, min(10, cutoff))
        query[f"ratings.{uid}.score"] = {"$lt": cutoff}

    elif payload.filter_type == "by_status":
        if not payload.statuses:
            raise HTTPException(
                status_code=400,
                detail="statuses list is required for by_status filter.",
            )
        picked = set(payload.statuses) & {"REJECTED"}
        query[f"status_{uid}"] = {"$in": list(picked)}

    elif payload.filter_type == "auto_rejected":
        query[f"ratings.{uid}.auto_reject"] = True

    # "all" is every job except worked-on ones. Deleting the user erases those.
    query["$nor"] = cleanup_keeps(uid, payload.filter_type == "by_status")

    count = await db.jobs.count_documents(query)

    if payload.dry_run:
        return {
            "dry_run": True,
            "would_delete": count,
            "filter_type": payload.filter_type,
            "target_email": target.get("email"),
        }

    if count == 0:
        return {"dry_run": False, "deleted": 0, "filter_type": payload.filter_type}

    result = await db.jobs.delete_many(query)
    await _audit(
        user,
        "jobs_cleanup",
        f"{target.get('email')}: {payload.filter_type}, {result.deleted_count} jobs",
    )
    print(
        f"[admin] Job cleanup: deleted {result.deleted_count} jobs "
        f"for user={target.get('_id')} filter={payload.filter_type}"
    )
    return {
        "dry_run": False,
        "deleted": result.deleted_count,
        "filter_type": payload.filter_type,
        "target_email": target.get("email"),
    }


# ── Inbox (user reports) and system log ──────────────────────────────────────
class InboxUpdate(BaseModel):
    status: Literal["open", "done"]


class InboxGrant(CreditTopup):
    key: str = Field(min_length=8, max_length=64)  # one per opening of the form


@router.post("/inbox/{message_id}/grant")
async def admin_inbox_grant(
    message_id: str, body: InboxGrant, user=Depends(get_current_user)
):
    """Credits for someone who asked, then the email telling them. The same key never adds
    twice, and a failed email never reads as failed credits."""
    _require_admin(user)
    db = get_database()
    msg = ObjectId.is_valid(message_id) and await db.support_messages.find_one(
        {"_id": ObjectId(message_id)}
    )
    if not msg or not msg.get("user_id"):
        raise HTTPException(status_code=404, detail="Message not found.")

    grant = {"_id": f"{message_id}:{body.key}"}
    before = await _claim(grant["_id"], body.values())
    try:
        # Safe to repeat: the same key adds and records once, and other values are refused.
        await add_user_credits(msg["user_id"], body, user)
    except BaseException:
        if not before:
            await _forget(grant["_id"])
        raise
    # One request sends the email. It is given back below if the email does not go out.
    mine = await db.credit_grants.update_one(
        {**grant, "emailed": {"$ne": True}}, {"$set": {"added": True, "emailed": True}}
    )
    if not mine.modified_count:
        return {"email_sent": True}

    valid = (
        f" (valid for {body.months} month{'' if body.months == 1 else 's'})"
        if body.months
        else ""
    )
    text = f"Hi, I added {body.credits} AI credits to your account{valid}. Enjoy."
    try:
        sent = bool(msg.get("email")) and bool(
            await _deliver(
                [msg["email"]], f"Re: your {settings.app_name} message", text
            )
        )
    except Exception as e:
        print(f"[admin] grant email failed: {e}")
        sent = False
    if not sent:
        await db.credit_grants.update_one(grant, {"$set": {"emailed": False}})
    else:
        await db.support_messages.update_one(
            {"_id": msg["_id"]},
            {
                "$set": {"status": "done"},
                "$push": {"replies": {"body": text, "at": datetime.now(timezone.utc)}},
            },
        )
    return {"email_sent": sent}


@router.get("/inbox")
async def admin_inbox(
    show: Literal["open", "all"] = "open", user=Depends(get_current_user)
):
    _require_admin(user)
    db = get_database()
    query = {"status": "open"} if show == "open" else {}
    docs = await db.support_messages.find(query).sort("created_at", -1).to_list(200)
    return {
        "open_count": await db.support_messages.count_documents({"status": "open"}),
        "messages": [
            {
                "id": str(d["_id"]),
                "user_id": d.get("user_id"),
                "email": d.get("email"),
                "name": d.get("name"),
                "kind": d.get("kind"),
                "message": d.get("message"),
                "status": d.get("status"),
                "replies": d.get("replies", []),
                "created_at": d.get("created_at"),
            }
            for d in docs
        ],
    }


@router.patch("/inbox/{message_id}")
async def admin_inbox_update(
    message_id: str, body: InboxUpdate, user=Depends(get_current_user)
):
    _require_admin(user)
    try:
        oid = ObjectId(message_id)
    except Exception:
        raise HTTPException(status_code=404, detail="Message not found.")
    res = await get_database().support_messages.update_one(
        {"_id": oid}, {"$set": {"status": body.status}}
    )
    if not res.matched_count:
        raise HTTPException(status_code=404, detail="Message not found.")
    return {"message": "Updated."}


@router.get("/system-log")
async def admin_system_log(
    days: int | None = Query(None, ge=1, le=365), user=Depends(get_current_user)
):
    """Job-source alerts, users whose last crawl failed, admin actions and sent mail,
    newest first. `days` keeps only that period."""
    _require_admin(user)
    db = get_database()
    since = datetime.now(timezone.utc) - timedelta(days=days) if days else None
    period = {"at": {"$gte": since}} if since else {}
    first_day = f"{since:%Y-%m-%d}" if since else ""
    alerts = []
    for a in await db.source_alerts.find({}).sort("_id", -1).to_list(500):
        source, _, day = str(a["_id"]).partition(":")
        if day < first_day:
            continue
        alerts.append({"source": source, "day": day, "kind": a.get("kind")})
    failed = []
    cursor = (
        db.users.find(
            {
                "crawl_status.errors.0": {"$exists": True},
                **({"crawl_status.at": {"$gte": since}} if since else {}),
            },
            {"email": 1, "crawl_status": 1},
        )
        .sort("crawl_status.at", -1)
        .limit(200)
    )
    async for u in cursor:
        st = u.get("crawl_status") or {}
        failed.append(
            {
                "email": u.get("email"),
                "at": st.get("at"),
                "errors": st.get("errors") or [],
                "stored": st.get("stored", 0),
            }
        )
    audit = [
        {
            "at": a["at"],
            "admin": a.get("admin"),
            "action": a["action"],
            "detail": a["detail"],
        }
        for a in await db.admin_log.find(period).sort("at", -1).to_list(500)
    ]
    mail = [
        {k: m.get(k) for k in ("at", "admin", "audience", "subject", "recipients")}
        for m in await db.mail_log.find(period).sort("at", -1).to_list(500)
    ]
    return {
        "source_alerts": alerts,
        "failed_crawls": failed,
        "audit": audit,
        "mail": mail,
    }


# ── AI billing ───────────────────────────────────────────────────────────────
class TopupBody(BaseModel):
    amount: float | None = None  # before VAT, in `currency`
    amount_usd: float | None = None  # the older form
    currency: str = "USD"
    usd_rate: float | None = None
    vat_pct: float = 0.0
    seller: str = ""
    note: str = ""


class ThresholdBody(BaseModel):
    low_usd: float


class PriceBody(BaseModel):
    provider: str
    model: str
    input_per_m: float
    output_per_m: float
    embedding_per_m: float = 0.0
    cached_input_per_m: float | None = None
    currency: str = "USD"
    usd_rate: float | None = None
    seller: str = ""


@router.get("/billing")
async def admin_billing(user=Depends(get_current_user)):
    _require_admin(user)
    from services import ai_billing

    data = await ai_billing.overview()
    prices = [
        {
            k: p[k]
            for k in (
                "provider",
                "model",
                "input_per_m",
                "output_per_m",
                "embedding_per_m",
                "cached_input_per_m",
                "effective_from",
                "seller",
            )
            if k in p
        }
        async for p in get_database().ai_prices.find({}).sort("_id", 1)
    ]
    from services import ai_credits

    rep = await ai_credits.credit_report(7)
    priced = {d["_id"] async for d in get_database().ai_prices.find({}, {"_id": 1})}
    catalog = await _catalog_pairs()
    alerts = {
        "catalog_unpriced": [
            f"{p}/{m}" for p, m in catalog if f"{p}|{m}" not in priced
        ],
        "unpriced_in_use": [
            f"{m['provider']}/{m['model']}"
            for m in rep["models"]
            if m["unpriced_calls"]
        ],
        "below_cost": rep["below_cost_models"],
    }
    from services import subscriptions

    return {
        **data,
        "prices": prices,
        "credit_alerts": alerts,
        "subscriptions": await subscriptions.overview(),
    }


@router.get("/earnings")
async def admin_earnings(user=Depends(get_current_user)):
    _require_admin(user)
    from services import earnings

    return await earnings.report()


class RenewalBody(BaseModel):
    renews_on: str | None = None  # "2027-01-31", empty clears it
    monthly_usd: float | None = None


@router.put("/billing/subscriptions/{source}")
async def admin_set_renewal(
    source: str, body: RenewalBody, user=Depends(get_current_user)
):
    _require_admin(user)
    from services import subscriptions

    try:
        await subscriptions.set_renewal(source, body.renews_on, body.monthly_usd)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    await _audit(
        user, "subscription_renewal", f"{source}: renews {body.renews_on or 'cleared'}"
    )
    return {"message": "Saved."}


@router.post("/billing/{provider}/topup")
async def admin_billing_topup(
    provider: str, body: TopupBody, user=Depends(get_current_user)
):
    _require_admin(user)
    from services import ai_billing

    amount = body.amount if body.amount is not None else body.amount_usd or 0
    try:
        await ai_billing.add_topup(
            provider,
            amount,
            body.note,
            currency=body.currency,
            usd_rate=body.usd_rate,
            vat_pct=body.vat_pct,
            seller=body.seller,
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    await _audit(
        user,
        "billing_topup",
        f"{provider}: {amount:.2f} {body.currency} +{body.vat_pct:g}% VAT {body.note}".strip(),
    )
    return {"message": "Recorded."}


@router.put("/billing/{provider}/threshold")
async def admin_billing_threshold(
    provider: str, body: ThresholdBody, user=Depends(get_current_user)
):
    _require_admin(user)
    from services import ai_billing

    try:
        await ai_billing.set_threshold(provider, body.low_usd)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    await _audit(
        user, "billing_threshold", f"{provider}: remind below ${body.low_usd:.2f}"
    )
    return {"message": "Saved."}


@router.put("/billing/prices")
async def admin_billing_price(body: PriceBody, user=Depends(get_current_user)):
    _require_admin(user)
    from services import ai_billing

    try:
        await ai_billing.set_price(
            body.provider,
            body.model,
            input_per_m=body.input_per_m,
            output_per_m=body.output_per_m,
            embedding_per_m=body.embedding_per_m,
            cached_input_per_m=body.cached_input_per_m,
            currency=body.currency,
            usd_rate=body.usd_rate,
            seller=body.seller,
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    await _audit(
        user,
        "billing_price",
        f"{body.provider}/{body.model}: {body.input_per_m}/M in, {body.output_per_m}/M out {body.currency}",
    )
    return {"message": "Saved."}


# ── Real-cost credits: settings, price history, suggestions, report ──────────
class CreditSettingsBody(BaseModel):
    margin_pct: float
    credit_value_usd: float
    free_daily_credits: int | None = None
    free_monthly_credits: int | None = None


@router.get("/billing/credit-settings")
async def get_credit_settings_route(user=Depends(get_current_user)):
    _require_admin(user)
    from services import ai_credits

    return {**await ai_credits.get_credit_settings(), **await _free_tier_fields()}


async def _free_tier_fields() -> dict:
    from services import ai_credits

    t = await ai_credits.get_free_tier()
    return {
        "free_daily_credits": t["daily_credits"],
        "free_monthly_credits": t["monthly_credits"],
    }


@router.put("/billing/credit-settings")
async def put_credit_settings_route(
    body: CreditSettingsBody, user=Depends(get_current_user)
):
    _require_admin(user)
    from services import ai_credits

    # Left out means unchanged. Sent but empty is refused, before anything is written.
    free_sent = bool(
        body.model_fields_set & {"free_daily_credits", "free_monthly_credits"}
    )
    try:
        if free_sent:
            ai_credits.check_free_tier(
                body.free_daily_credits, body.free_monthly_credits
            )
        out = await ai_credits.set_credit_settings(
            body.margin_pct, body.credit_value_usd
        )
        if free_sent:
            await ai_credits.set_free_tier(
                body.free_daily_credits, body.free_monthly_credits
            )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    out = {**out, **await _free_tier_fields()}
    await _audit(
        user,
        "credit_settings",
        f"margin {out['margin_pct']}%, credit value ${out['credit_value_usd']}, free {out['free_daily_credits']}/day {out['free_monthly_credits']}/month",
    )
    return out


async def _catalog_pairs() -> list[tuple[str, str]]:
    seen: dict = {}
    async for d in get_database().rating_models.find({}, {"provider": 1, "model": 1}):
        seen[(d["provider"], d["model"])] = 1
    return list(seen)


@router.get("/billing/price-history")
async def price_history_route(
    provider: str, model: str, user=Depends(get_current_user)
):
    _require_admin(user)
    from services import ai_credits

    return {"history": await ai_credits.price_history(provider, model)}


@router.get("/billing/price-lookup")
async def price_lookup_route(provider: str, model: str, user=Depends(get_current_user)):
    """Price to pre-fill the Add model form: the saved one, else an unverified suggestion."""
    _require_admin(user)
    from services import ai_credits, price_source
    from services.llm import normalize_provider

    p = normalize_provider(provider.strip()) or provider.strip()
    saved = await ai_credits.get_price(p, model.strip())
    row = saved or await price_source.lookup_one(p, model.strip())
    if not row:
        return {"price": None}
    return {
        "price": {
            k: row.get(k) for k in ("input_per_m", "output_per_m", "cached_input_per_m")
        },
        "source": "saved" if saved else "suggestion",
    }


@router.post("/billing/price-suggestions/refresh")
async def refresh_price_suggestions(user=Depends(get_current_user)):
    """Admin button "Fetch suggested prices". Never applies anything."""
    _require_admin(user)
    from services import price_source

    out = await price_source.refresh(await _catalog_pairs())
    await _audit(
        user, "price_suggestions_fetch", "ok" if out.get("ok") else "source down"
    )
    return out


@router.get("/billing/price-suggestions")
async def get_price_suggestions(user=Depends(get_current_user)):
    _require_admin(user)
    from services import price_source

    return await price_source.suggestions(await _catalog_pairs())


class SuggestionApply(BaseModel):
    provider: str
    model: str


@router.post("/billing/price-suggestions/apply")
async def apply_price_suggestion(body: SuggestionApply, user=Depends(get_current_user)):
    """The admin approves ONE suggested price. One call, one model."""
    _require_admin(user)
    from services import price_source

    try:
        row = await price_source.apply_one(body.provider.strip(), body.model.strip())
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    await _audit(
        user,
        "price_suggestion_applied",
        f"{body.provider}/{body.model}: ${row['input_per_m']}/M in, ${row['output_per_m']}/M out",
    )
    return {"message": "Applied."}


@router.get("/billing/credit-report")
async def credit_report(days: int = 7, user=Depends(get_current_user)):
    """Real provider cost vs credits charged (as USD) per model, net of refunds."""
    _require_admin(user)
    from services import ai_credits

    days = 30 if days >= 30 else 7
    return await ai_credits.credit_report(days)


# ── JSearch usage ────────────────────────────────────────────────────────────


class SearchSettings(BaseModel):
    monthly_free_cap: int | None = Field(None, ge=0, le=100000)
    monthly_total_cap: int | None = Field(None, ge=0, le=100000)
    per_user_daily_limit: int | None = Field(None, ge=0, le=1000)
    allow_paid: bool | None = None


@router.get("/search-usage")
async def admin_search_usage(user=Depends(get_current_user)):
    _require_admin(user)
    from services import jsearch_budget

    return await jsearch_budget.usage()


@router.patch("/search-settings")
async def admin_search_settings(body: SearchSettings, user=Depends(get_current_user)):
    _require_admin(user)
    from services import jsearch_budget

    patch = body.model_dump(exclude_none=True)
    cfg = {**await jsearch_budget.get_settings(), **patch}
    if cfg["monthly_total_cap"] < cfg["monthly_free_cap"]:
        raise HTTPException(
            status_code=422,
            detail="The monthly total (free + paid) cannot be below the free requests.",
        )
    saved = await jsearch_budget.save_settings(patch)
    await _audit(user, "search_settings", str(patch))
    return saved


@router.get("/search-requests")
async def admin_search_requests(
    user_q: str = Query("", alias="user", max_length=200),
    date_from: str = Query("", max_length=10),
    date_to: str = Query("", max_length=10),
    tier: Literal["", "free", "paid", "cache"] = "",
    ok: Literal["", "yes", "no"] = "",
    skip: int = Query(0, ge=0, le=100000),
    limit: int = Query(50, ge=1, le=200),
    user=Depends(get_current_user),
):
    """The request log, newest first. `user` is an email (part of it) or a user id."""
    _require_admin(user)
    db = get_database()
    q: dict = {"provider": "jsearch"}
    if user_q.strip():
        needle = user_q.strip()
        ids = [
            str(u["_id"])
            async for u in db.users.find(
                {"email": {"$regex": re.escape(needle), "$options": "i"}}, {"_id": 1}
            ).limit(50)
        ]
        q["user_id"] = {"$in": [*ids, needle]}
    when: dict = {}
    try:
        if date_from:
            when["$gte"] = datetime.fromisoformat(date_from).replace(
                tzinfo=timezone.utc
            )
        if date_to:
            when["$lt"] = datetime.fromisoformat(date_to).replace(
                tzinfo=timezone.utc
            ) + timedelta(days=1)
    except ValueError:
        raise HTTPException(status_code=422, detail="Dates look like 2026-12-31.")
    if when:
        q["at"] = when
    if tier:
        q["tier"] = tier
    if ok:
        q["ok"] = ok == "yes"
    total = await db.search_requests.count_documents(q)
    rows = [
        r
        async for r in db.search_requests.find(q).sort("at", -1).skip(skip).limit(limit)
    ]
    emails = {
        str(u["_id"]): u.get("email", "")
        async for u in db.users.find(
            {
                "_id": {
                    "$in": [
                        ObjectId(r["user_id"])
                        for r in rows
                        if ObjectId.is_valid(r["user_id"])
                    ]
                }
            },
            {"email": 1},
        )
    }
    for r in rows:
        r["id"] = str(r.pop("_id"))
        r["user_email"] = emails.get(r["user_id"], "")
    return {"total": total, "requests": rows}


# ── Health ───────────────────────────────────────────────────────────────────
@router.get("/health-report")
async def admin_health_report(user=Depends(get_current_user)):
    _require_admin(user)
    import time

    from services import ai_billing, api_quota, jsearch_budget, search_cache
    from services.email import smtp_configured
    from services.llm import provider_api_key
    from services.runtime import COMMITS
    from services.scheduler import scheduler

    db = get_database()
    t0 = time.perf_counter()
    try:
        await db.command("ping")
        database = {"ok": True, "ms": round((time.perf_counter() - t0) * 1000)}
    except Exception:
        database = {"ok": False, "ms": None}

    state = await db.system_state.find_one({"_id": "auto_cycle"}) or {}
    billing = (await ai_billing.overview())["providers"]
    since = datetime.now(timezone.utc) - timedelta(hours=24)
    out = {
        "database": database,
        "commits": COMMITS,
        "smtp": smtp_configured(),
        "providers": {
            p: bool(provider_api_key(p))
            for p in ("openai", "mistral", "deepseek", "xai", "anthropic")
        },
        "job_sources": {
            **(
                {"jooble": bool(settings.jooble_api_key)}
                if settings.jooble_enabled
                else {}
            ),
            "jsearch": bool(settings.openwebninja_api_key),
        },
        "jsearch_quota": await api_quota.usage("jsearch", settings.jsearch_monthly_cap),
        "jsearch_usage": await jsearch_budget.usage(),
        "scheduler": {
            "running": bool(scheduler.running),
            "last_cycle_started": state.get("started_at"),
            "last_cycle_finished": state.get("finished_at"),
            "last_cycle_users": state.get("users_due"),
        },
        "crawl_failures_24h": await db.users.count_documents(
            {
                "crawl_status.errors.0": {"$exists": True},
                "crawl_status.at": {"$gte": since},
            }
        ),
        "source_alerts_24h": await db.source_alerts.count_documents({}),
        "inbox_open": await db.support_messages.count_documents({"status": "open"}),
        "search_cache": dict(search_cache.stats),
        "billing": [
            {
                "provider": b["provider"],
                "status": b["status"],
                "remaining_usd": b["remaining_usd"],
            }
            for b in billing
        ],
    }
    bad = not database["ok"] or any(b["status"] == "empty" for b in billing)
    warn = (
        not out["scheduler"]["running"]
        or not out["smtp"]
        or any(b["status"] == "low" for b in billing)
        or any(b["unpriced_models"] for b in billing)
        or out["crawl_failures_24h"] > 0
    )
    out["overall"] = "bad" if bad else "warn" if warn else "ok"
    return out


# ── Admin mail ───────────────────────────────────────────────────────────────
MAIL_BROADCAST_CAP = 300


class ReplyBody(BaseModel):
    body: str


class MailBody(BaseModel):
    audience: Literal["user", "all"]
    category: Literal["notice", "promo"] = "notice"
    user_id: str | None = None
    subject: str
    body: str
    dry_run: bool = False
    confirm_count: int | None = None


def _need_smtp():
    if not smtp_configured():
        raise HTTPException(
            status_code=http_status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Email sending is not set up on the server.",
        )


async def _deliver(
    recipients: list[str],
    subject: str,
    body: str,
    footers: dict[str, str] | None = None,
) -> int:
    import asyncio

    ok = 0
    for to in recipients:
        try:
            await asyncio.to_thread(
                send_admin_message_email,
                to_email=to,
                subject=subject,
                body=body + (footers or {}).get(to, ""),
            )
            ok += 1
        except Exception:
            pass
        if len(recipients) > 1:
            await asyncio.sleep(0.3)  # stay under SMTP rate limits
    return ok


@router.post("/inbox/{message_id}/reply")
async def admin_inbox_reply(
    message_id: str, body: ReplyBody, user=Depends(get_current_user)
):
    _require_admin(user)
    text = body.body.strip()
    if not text or len(text) > 5000:
        raise HTTPException(
            status_code=422, detail="Write a reply (up to 5000 characters)."
        )
    _need_smtp()
    db = get_database()
    try:
        oid = ObjectId(message_id)
    except Exception:
        raise HTTPException(status_code=404, detail="Message not found.")
    msg = await db.support_messages.find_one({"_id": oid})
    if not msg or not msg.get("email"):
        raise HTTPException(status_code=404, detail="Message not found.")
    sent = await _deliver([msg["email"]], f"Re: your {settings.app_name} message", text)
    if not sent:
        raise HTTPException(
            status_code=502, detail="The email could not be sent. Try again."
        )
    await db.support_messages.update_one(
        {"_id": oid},
        {
            "$set": {"status": "done"},
            "$push": {"replies": {"body": text, "at": datetime.now(timezone.utc)}},
        },
    )
    await _audit(user, "inbox_reply", f"replied to {msg['email']}")
    return {"message": "Reply sent."}


@router.post("/mail/send")
async def admin_mail_send(
    body: MailBody, background: BackgroundTasks, user=Depends(get_current_user)
):
    _require_admin(user)
    subject, text = body.subject.strip(), body.body.strip()
    if not subject or not text or len(subject) > 150 or len(text) > 5000:
        raise HTTPException(status_code=422, detail="Add a subject and a message.")
    db = get_database()
    footers: dict[str, str] | None = None
    if body.audience == "user":
        if not body.user_id or not ObjectId.is_valid(body.user_id):
            raise HTTPException(status_code=422, detail="Pick a user.")
        target = await db.users.find_one({"_id": ObjectId(body.user_id)}, {"email": 1})
        if not target or not target.get("email"):
            raise HTTPException(status_code=404, detail="User not found.")
        recipients = [target["email"]]
    else:
        query = {"suspended": {"$ne": True}, "email": {"$exists": True, "$ne": ""}}
        if body.category == "promo":
            query["marketing_opt_in"] = True  # offers only to people who said yes
        people = [u async for u in db.users.find(query, {"email": 1})]
        recipients = [u["email"] for u in people]
        if body.category == "promo":
            from routes.support import unsubscribe_token

            base = settings.frontend_url.rstrip("/")
            footers = {
                u["email"]: (
                    "\n\n--\nYou get this because you opted in to offers and news. "
                    f"Unsubscribe: {base}/api/support/unsubscribe?token={unsubscribe_token(str(u['_id']))}\n"
                )
                for u in people
            }
        if len(recipients) > MAIL_BROADCAST_CAP:
            raise HTTPException(
                status_code=422,
                detail=f"More than {MAIL_BROADCAST_CAP} recipients. Send to a smaller group.",
            )
    if body.dry_run:
        return {"recipients": len(recipients), "sample": recipients[:5]}
    if body.audience == "all" and body.confirm_count != len(recipients):
        raise HTTPException(
            status_code=422,
            detail=f"This sends to {len(recipients)} people. Confirm that number to send.",
        )
    _need_smtp()
    await db.mail_log.insert_one(
        {
            "at": datetime.now(timezone.utc),
            "admin": user.get("email"),
            "audience": body.audience,
            "category": body.category,
            "subject": subject,
            "recipients": len(recipients),
        }
    )
    await _audit(
        user, "mail_send", f"{body.audience}: {subject} ({len(recipients)} recipients)"
    )
    background.add_task(_deliver, recipients, subject, text, footers)
    return {
        "message": f"Sending to {len(recipients)} people.",
        "recipients": len(recipients),
    }


@router.get("/mail/log")
async def admin_mail_log(user=Depends(get_current_user)):
    _require_admin(user)
    docs = await get_database().mail_log.find({}).sort("at", -1).to_list(50)
    return {
        "mail": [
            {k: d.get(k) for k in ("at", "admin", "audience", "subject", "recipients")}
            for d in docs
        ]
    }


# ── Announcements ────────────────────────────────────────────────────────────
class AnnouncementBody(BaseModel):
    title: str
    body: str
    kind: Literal["downtime", "feature", "promo", "info"]
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    link_url: str | None = None
    link_label: str | None = None


class AnnouncementToggle(BaseModel):
    active: bool


def _admin_ann(d: dict) -> dict:
    return {
        "id": str(d["_id"]),
        **{
            k: d.get(k)
            for k in (
                "title",
                "body",
                "kind",
                "active",
                "starts_at",
                "ends_at",
                "link_url",
                "link_label",
                "created_at",
            )
        },
    }


@router.get("/announcements")
async def admin_announcements(user=Depends(get_current_user)):
    _require_admin(user)
    docs = (
        await get_database().announcements.find({}).sort("created_at", -1).to_list(100)
    )
    return {"announcements": [_admin_ann(d) for d in docs]}


@router.post("/announcements")
async def admin_announcement_create(
    body: AnnouncementBody, user=Depends(get_current_user)
):
    _require_admin(user)
    title, text = body.title.strip(), body.body.strip()
    if not title or not text or len(title) > 120 or len(text) > 600:
        raise HTTPException(status_code=422, detail="Add a short title and message.")
    link = (body.link_url or "").strip() or None
    if link and not (
        link.startswith("/")
        and not link.startswith("//")
        or link.startswith("https://")
    ):
        raise HTTPException(
            status_code=422, detail="Link must start with / or https://."
        )
    doc = {
        "title": title,
        "body": text,
        "kind": body.kind,
        "starts_at": body.starts_at,
        "ends_at": body.ends_at,
        "link_url": link,
        "link_label": (body.link_label or "").strip()[:40] or None,
        "active": True,
        "created_at": datetime.now(timezone.utc),
    }
    res = await get_database().announcements.insert_one(doc)
    await _audit(user, "announcement_create", f"{body.kind}: {title}")
    return {"id": str(res.inserted_id)}


@router.patch("/announcements/{announcement_id}")
async def admin_announcement_toggle(
    announcement_id: str, body: AnnouncementToggle, user=Depends(get_current_user)
):
    _require_admin(user)
    if not ObjectId.is_valid(announcement_id):
        raise HTTPException(status_code=404, detail="Not found.")
    res = await get_database().announcements.update_one(
        {"_id": ObjectId(announcement_id)}, {"$set": {"active": body.active}}
    )
    if not res.matched_count:
        raise HTTPException(status_code=404, detail="Not found.")
    return {"message": "Updated."}


@router.delete("/announcements/{announcement_id}")
async def admin_announcement_delete(
    announcement_id: str, user=Depends(get_current_user)
):
    _require_admin(user)
    if ObjectId.is_valid(announcement_id):
        await get_database().announcements.delete_one(
            {"_id": ObjectId(announcement_id)}
        )
    await _audit(user, "announcement_delete", announcement_id)
    return {"message": "Deleted."}


# ── Overview (dashboard numbers) ─────────────────────────────────────────────
@router.get("/overview")
async def admin_overview(user=Depends(get_current_user)):
    _require_admin(user)
    from services.runtime import COMMITS, STARTED_AT, uptime_seconds

    db = get_database()
    now = datetime.now(timezone.utc)
    day = lambda n: now - timedelta(days=n)  # noqa: E731

    days = [(now - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(13, -1, -1)]
    by_day = {d: {"day": d, "cost_usd": 0.0, "calls": 0, "tokens": 0} for d in days}
    by_model: dict[str, dict] = {}
    async for d in db.ai_spend.find({"day": {"$gte": days[0]}}):
        row = by_day.get(d["day"])
        toks = (
            d.get("prompt_tokens", 0)
            + d.get("completion_tokens", 0)
            + d.get("embedding_tokens", 0)
        )
        if row:
            row["cost_usd"] = round(row["cost_usd"] + d.get("cost_usd", 0.0), 6)
            row["calls"] += d.get("calls", 0)
            row["tokens"] += toks
        m = by_model.setdefault(
            f"{d['provider']}|{d['model']}",
            {
                "provider": d["provider"],
                "model": d["model"],
                "calls": 0,
                "tokens": 0,
                "cost_usd": 0.0,
            },
        )
        m["calls"] += d.get("calls", 0)
        m["tokens"] += toks
        m["cost_usd"] = round(m["cost_usd"] + d.get("cost_usd", 0.0), 6)

    # Credits actually charged this calendar month, from the usage log. The per-user
    # usage.ai_month counter is only reset on a user's next call, so idle users kept old totals.
    month_start = datetime.now(timezone.utc).replace(
        day=1, hour=0, minute=0, second=0, microsecond=0
    )
    spent = await db.ai_usage_log.aggregate(
        [
            {"$match": {"at": {"$gte": month_start}, "credits_charged": {"$gt": 0}}},
            {"$group": {"_id": "$user_id", "credits": {"$sum": "$credits_charged"}}},
            {"$sort": {"credits": -1}},
            {"$limit": 5},
        ]
    ).to_list(5)
    emails = {
        str(u["_id"]): u.get("email", "")
        async for u in db.users.find(
            {"_id": {"$in": [ObjectId(r["_id"]) for r in spent]}}, {"email": 1}
        )
    }
    credit_rows = await db.users.aggregate(
        [
            {"$match": {"credits_topup.tokens": {"$gt": 0}}},
            {
                "$group": {
                    "_id": None,
                    "granted": {"$sum": "$credits_topup.tokens"},
                    "used": {"$sum": "$credits_topup.used"},
                    "holders": {"$sum": 1},
                }
            },
        ]
    ).to_list(1)
    cr = credit_rows[0] if credit_rows else {"granted": 0, "used": 0, "holders": 0}
    return {
        "uptime_seconds": uptime_seconds(),
        "started_at": STARTED_AT,
        "commit": COMMITS[0] if COMMITS else None,
        "model_requests": await db.users.count_documents(
            {"$or": [{f[2]: {"$ne": None}} for f in PURPOSE_USER_FIELDS.values()]}
        ),
        "users": {
            "total": await db.users.count_documents({}),
            "new_7d": await db.users.count_documents({"created_at": {"$gte": day(7)}}),
            "active_24h": await db.users.count_documents(
                {"last_active_at": {"$gte": day(1)}}
            ),
            "active_7d": await db.users.count_documents(
                {"last_active_at": {"$gte": day(7)}}
            ),
            "with_cv": await db.users.count_documents({"cv": {"$exists": True}}),
            "suspended": await db.users.count_documents({"suspended": True}),
        },
        "jobs": {
            "total": await db.jobs.count_documents({}),
            "new_24h": await db.jobs.count_documents({"crawled_at": {"$gte": day(1)}}),
        },
        "ai": {
            "spend_by_day": list(by_day.values()),
            "by_model": sorted(
                by_model.values(), key=lambda m: -m["cost_usd"] or -m["tokens"]
            )[:8],
            "failures_24h": (await _ai_summary(1))["failures"],
            "escalations_24h": (await _ai_summary(1))["escalations"],
            "top_users": [
                {
                    "email": emails[r["_id"]],
                    "tokens": r["credits"] * settings.credit_tokens,
                }
                for r in spent
                if r["_id"] in emails  # deleted accounts drop out
            ],
        },
        "credits": {
            "granted_tokens": cr["granted"],
            "remaining_tokens": max(cr["granted"] - cr["used"], 0),
            "holders": cr["holders"],
            "token_per_credit": settings.credit_tokens,
        },
    }


# ── Plans and offers ─────────────────────────────────────────────────────────
class PlanBody(BaseModel):
    name: str = Field(..., max_length=40)
    daily_credits: int = Field(..., ge=1, le=100_000)
    monthly_credits: int = Field(..., ge=1, le=3_000_000)
    searches: int = Field(..., ge=1, le=100)
    price_usd: float | None = Field(None, ge=0, le=10_000)

    @field_validator("name")
    @classmethod
    def _named(cls, v):
        if not v.strip():
            raise ValueError("Give the plan a name.")
        return v.strip()

    @model_validator(mode="after")
    def _month_covers_a_day(self):
        if self.monthly_credits < self.daily_credits:
            raise ValueError("A month cannot give less than a day.")
        return self


class UserPlanBody(BaseModel):
    plan_id: str | None = None  # None: back to the free tier
    days: int | None = Field(None, ge=1, le=3650)  # None: no end date
    paid_usd: float | None = Field(None, ge=0, le=1_000_000)
    key: str | None = Field(None, min_length=8, max_length=64)


def _oid(value: str, what: str) -> ObjectId:
    if not ObjectId.is_valid(value):
        raise HTTPException(status_code=404, detail=f"{what} not found.")
    return ObjectId(value)


def _on_plan(plan_id: str) -> dict:
    now = datetime.now(timezone.utc)
    return {
        "plan.id": plan_id,
        "$or": [{"plan.until": None}, {"plan.until": {"$gt": now}}],
    }


@router.get("/plans")
async def admin_plans(user=Depends(get_current_user)):
    _require_admin(user)
    from services import ai_credits
    from services.ai_models import chosen_model

    db = get_database()
    rows = []
    async for p in db.plans.find({}).sort("daily_credits", 1):
        pid = str(p.pop("_id"))
        rows.append(
            {**p, "id": pid, "users": await db.users.count_documents(_on_plan(pid))}
        )
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    unlimited = []
    query = {
        "$or": [
            {"admin_overrides.full_access": True},
            {
                "admin_overrides.full_access_until": {
                    "$gt": datetime.now(timezone.utc).isoformat()
                }
            },
            {
                "admin_overrides.daily_token_limit": 0,
                "admin_overrides.monthly_token_limit": 0,
            },
        ]
    }
    async for u in db.users.find(
        query, {"email": 1, "admin_overrides": 1, "usage.ai_month": 1}
    ):
        spent = (u.get("usage") or {}).get("ai_month") or {}
        unlimited.append(
            {
                "id": str(u["_id"]),
                "email": u.get("email"),
                "until": u["admin_overrides"].get("full_access_until"),
                "month_cost_usd": (
                    spent.get("estimated_cost_usd", 0.0)
                    if spent.get("month") == month
                    else 0.0
                ),
            }
        )
    cs = await ai_credits.get_credit_settings()
    pack = None
    try:
        pack = await ai_credits.estimate_credits(
            "pack", *(await chosen_model({}, "apply_pack"))
        )
    except Exception:  # no default model yet: the page shows no CV estimate
        pass
    return {
        "free": {
            **await _free_tier_fields(),
            "searches": settings.free_search_limit,
            "users": await db.users.count_documents({"plan.id": None}),
        },
        "plans": rows,
        "unlimited": unlimited,
        "total_users": await db.users.count_documents({}),
        # what one credit really costs us, without the margin
        "credit_cost_usd": cs["credit_value_usd"] / (1 + cs["margin_pct"] / 100),
        "pack_credits": pack["credits"] if pack else None,
    }


@router.post("/plans")
async def admin_plan_create(body: PlanBody, user=Depends(get_current_user)):
    _require_admin(user)
    res = await get_database().plans.insert_one(body.model_dump())
    await _audit(
        user,
        "plan_create",
        f"{body.name}: {body.daily_credits} a day, {body.monthly_credits} a month",
    )
    return {"id": str(res.inserted_id)}


@router.put("/plans/{plan_id}")
async def admin_plan_update(
    plan_id: str, body: PlanBody, user=Depends(get_current_user)
):
    _require_admin(user)
    res = await get_database().plans.update_one(
        {"_id": _oid(plan_id, "Plan")}, {"$set": body.model_dump()}
    )
    if not res.matched_count:
        raise HTTPException(status_code=404, detail="Plan not found.")
    await _audit(
        user,
        "plan_change",
        f"{body.name}: {body.daily_credits} a day, {body.monthly_credits} a month",
    )
    return {"message": "Saved."}


@router.delete("/plans/{plan_id}")
async def admin_plan_delete(plan_id: str, user=Depends(get_current_user)):
    _require_admin(user)
    db, oid = get_database(), _oid(plan_id, "Plan")
    used = await db.users.count_documents(_on_plan(plan_id))
    if used:
        raise HTTPException(
            status_code=409,
            detail=f"{used} user{'' if used == 1 else 's'} on this plan. Move them first.",
        )
    gone = await db.plans.find_one_and_delete({"_id": oid})
    if gone:
        await _audit(user, "plan_delete", gone["name"])
    return {"message": "Deleted."}


@router.put("/users/{user_id}/plan")
async def admin_set_user_plan(
    user_id: str, body: UserPlanBody, user=Depends(get_current_user)
):
    """Put a user on a plan. Their private limits and full access end: the plan decides."""
    _require_admin(user)
    db, oid = get_database(), _oid(user_id, "User")
    plan = None
    if body.plan_id:
        plan = await db.plans.find_one({"_id": _oid(body.plan_id, "Plan")})
        if not plan:
            raise HTTPException(status_code=404, detail="Plan not found.")
    until = (
        datetime.now(timezone.utc) + timedelta(days=body.days)
        if plan and body.days
        else None
    )
    change: dict = {
        "$set": {
            "admin_overrides.full_access": False,
            "admin_overrides.full_access_until": None,
        },
        "$unset": {
            f"admin_overrides.{k}": ""
            for k in ("search_limit", "daily_token_limit", "monthly_token_limit")
        },
    }
    if plan:
        change["$set"]["plan"] = {"id": str(plan["_id"]), "until": until}
    else:
        change["$unset"]["plan"] = ""
    once = f"plan:{user_id}:{body.key or uuid4().hex}"
    before = await _claim(once, body.model_dump(exclude={"key"}))
    saved = bool(before and before["added"])
    if saved:  # not again: the plan may have been changed since
        target = await db.users.find_one({"_id": oid}) or {}
        until = (target.get("plan") or {}).get("until")
    else:  # also after a crash: the same plan twice is the same plan
        try:
            target = await db.users.find_one_and_update({"_id": oid}, change)
            if not target:
                raise HTTPException(status_code=404, detail="User not found.")
        except Exception:
            await _forget(once)
            raise
        await _added(once)
    paid = (
        plan
        and body.paid_usd
        and await _payment(
            "The plan is",
            user_id,
            body.paid_usd,
            0,
            f"{plan['name']} plan",
            user.get("email", ""),
            once,
        )
    )
    if paid or not saved:
        await _audit(
            user,
            "user_plan",
            f"{target.get('email')}: {plan['name'] if plan else 'free tier'}"
            + (f" until {until:%Y-%m-%d}" if until else "")
            + (f", paid ${body.paid_usd:.2f}" if plan and body.paid_usd else ""),
        )
    return {"message": "Saved.", "until": until}


class PromoBody(BaseModel):
    name: str = Field(..., max_length=60)
    kind: Literal["credits", "pack"]
    amount: int = Field(..., ge=1, le=100_000)  # credits, or free CVs, for each person
    audience: str = "all"  # "all", "free" or a plan id
    code: str | None = Field(None, max_length=40)  # None: everybody gets it by itself
    starts_at: datetime
    ends_at: datetime
    max_people: int = Field(..., ge=1, le=100_000)  # an offer always has a highest cost
    message: str = Field("", max_length=600)  # shown to users in the bar at the top

    @field_validator("name")
    @classmethod
    def _named(cls, v):
        if not v.strip():
            raise ValueError("Give the offer a name.")
        return v.strip()

    @field_validator("code")
    @classmethod
    def _code(cls, v):
        v = (v or "").strip().upper()
        if v and not re.fullmatch(r"[A-Z0-9_-]{3,40}", v):
            raise ValueError("A code is 3 to 40 letters, numbers or dashes.")
        return v or None

    @field_validator("starts_at", "ends_at")
    @classmethod
    def _utc(cls, v):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)

    @model_validator(mode="after")
    def _ends_later(self):
        if self.ends_at <= max(self.starts_at, datetime.now(timezone.utc)):
            raise ValueError("The offer must end after it starts, and not in the past.")
        if self.kind == "pack" and self.amount > 20:
            raise ValueError("Give at most 20 free CVs to one person.")
        return self


@router.get("/promos")
async def admin_promos(user=Depends(get_current_user)):
    _require_admin(user)
    rows = []
    async for p in get_database().promos.find({}).sort("starts_at", -1).limit(100):
        p.pop("announcement_id", None)
        rows.append({"id": str(p.pop("_id")), **p})
    return {"promos": rows}


@router.post("/promos")
async def admin_promo_create(body: PromoBody, user=Depends(get_current_user)):
    _require_admin(user)
    db = get_database()
    if body.audience not in ("all", "free") and not (
        ObjectId.is_valid(body.audience)
        and await db.plans.find_one({"_id": ObjectId(body.audience)})
    ):
        raise HTTPException(status_code=422, detail="Pick who gets the offer.")
    if body.code and await db.promos.find_one({"code": body.code}):
        raise HTTPException(status_code=422, detail="This code was used before.")
    doc = {
        **body.model_dump(exclude={"message"}),
        "claimed": 0,
        "stopped": False,
        "created_at": datetime.now(timezone.utc),
    }
    if body.message.strip():
        bar = await db.announcements.insert_one(
            {
                "title": body.name,
                "body": body.message.strip(),
                "kind": "promo",
                "starts_at": body.starts_at,
                "ends_at": body.ends_at,
                "link_url": None,
                "link_label": None,
                "active": True,
                "created_at": datetime.now(timezone.utc),
            }
        )
        doc["announcement_id"] = bar.inserted_id
    res = await db.promos.insert_one(doc)
    await _audit(
        user,
        "offer_create",
        f"{body.name}: {body.amount} {body.kind} each, up to {body.max_people} people",
    )
    return {"id": str(res.inserted_id)}


@router.post("/promos/{promo_id}/stop")
async def admin_promo_stop(promo_id: str, user=Depends(get_current_user)):
    _require_admin(user)
    from services import promos

    promo = await promos.stop(_oid(promo_id, "Offer"))
    if not promo:
        raise HTTPException(status_code=404, detail="Offer not found.")
    await _audit(user, "offer_stop", promo["name"])
    return {"message": "Stopped."}


# ── AI events, chat routing, export ──────────────────────────────────────────
class ChatRoutingBody(BaseModel):
    enabled: bool
    strong: dict[str, str] = {}


@router.get("/ai-events")
async def admin_ai_events(
    kind: str | None = None,
    operation: str | None = None,
    days: int = 14,
    user=Depends(get_current_user),
):
    _require_admin(user)
    from services import ai_events

    days = max(1, min(days, 60))
    query: dict = {"at": {"$gte": datetime.now(timezone.utc) - timedelta(days=days)}}
    if kind:
        query["kind"] = kind
    if operation:
        query["operation"] = operation
    docs = await get_database().ai_events.find(query).sort("at", -1).to_list(500)
    return {
        "summary": await ai_events.summary(days),
        "events": [
            {**{k: v for k, v in d.items() if k != "_id"}, "id": str(d["_id"])}
            for d in docs
        ],
    }


@router.get("/chat-routing")
async def admin_chat_routing_get(user=Depends(get_current_user)):
    _require_admin(user)
    from services import chat_routing

    return await chat_routing.get_config()


@router.put("/chat-routing")
async def admin_chat_routing_put(body: ChatRoutingBody, user=Depends(get_current_user)):
    _require_admin(user)
    from services import chat_routing

    await chat_routing.save_config(enabled=body.enabled, strong=body.strong)
    cfg = await chat_routing.get_config()
    await _audit(
        user,
        "chat_routing",
        f"{'on' if cfg['enabled'] else 'off'}: "
        + (
            ", ".join(f"{p}={m}" for p, m in cfg["strong"].items())
            or "no strong models"
        ),
    )
    return cfg


_EXPORTS = {
    # name: (collection, sort field, columns)
    "ai_events": (
        "ai_events",
        "at",
        [
            "at",
            "kind",
            "operation",
            "email",
            "provider",
            "model",
            "from_model",
            "to_model",
            "detail",
        ],
    ),
    "ai_spend": (
        "ai_spend",
        "day",
        [
            "day",
            "provider",
            "model",
            "calls",
            "prompt_tokens",
            "completion_tokens",
            "embedding_tokens",
            "cost_usd",
            "unpriced_calls",
        ],
    ),
    "audit": ("admin_log", "at", ["at", "admin", "action", "detail"]),
    "mail": (
        "mail_log",
        "at",
        ["at", "admin", "audience", "category", "subject", "recipients"],
    ),
    "inbox": (
        "support_messages",
        "created_at",
        ["created_at", "email", "kind", "status", "message"],
    ),
    "users": (
        "users",
        "created_at",
        [
            "email",
            "name",
            "created_at",
            "last_active_at",
            "suspended",
            "marketing_opt_in",
            "usage.ai_month.total_tokens",
            "credits_topup.tokens",
            "credits_topup.used",
        ],
    ),
}


def _cell(doc: dict, path: str):
    cur = doc
    for part in path.split("."):
        cur = cur.get(part) if isinstance(cur, dict) else None
    if isinstance(cur, datetime):
        return cur.isoformat()
    if isinstance(cur, list):
        return "; ".join(str(x) for x in cur)
    return "" if cur is None else cur


def _safe(v):
    """Stop spreadsheet formulas: text from users must not run when opened."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return v


@router.get("/export/{name}")
async def admin_export(
    name: str,
    format: Literal["csv", "json"] = "csv",
    days: int = 90,
    user=Depends(get_current_user),
):
    _require_admin(user)
    if name not in _EXPORTS:
        raise HTTPException(status_code=404, detail="Unknown export.")
    import csv
    import io

    from fastapi.responses import JSONResponse, Response

    coll, sort_field, cols = _EXPORTS[name]
    docs = await get_database()[coll].find({}).sort(sort_field, -1).to_list(5000)
    rows = [{c: _cell(d, c) for c in cols} for d in docs]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    headers = {
        "Content-Disposition": f'attachment; filename="jobradar-{name}-{stamp}.{format}"'
    }
    if format == "json":
        return JSONResponse(rows, headers=headers)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(cols)
    for r in rows:
        w.writerow([_safe(r[c]) for c in cols])
    return Response(buf.getvalue(), media_type="text/csv", headers=headers)


async def _ai_summary(days: int) -> dict:
    from services import ai_events

    return await ai_events.summary(days)
