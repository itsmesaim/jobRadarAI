"""
Admin-managed AI model catalog - one picker per job: "rating" (bulk job
scores), "apply_pack" (tailored CV + cover letter), "cv_parsing" (upload →
structured JSON). One doc per (provider, model, purpose); the same
provider/model can appear under more than one purpose as separate rows.

Admin adds/edits/disables models from the Admin panel - no code change or
deploy needed - and Settings' pickers list whatever's active for that
purpose. Users can freely switch between any active entry for a purpose,
including off an admin-granted custom model, since picking any catalog entry
overwrites the model field too (self-service revert, no special case).
"""

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import urlparse

from bson import ObjectId

from config import settings
from services.llm import normalize_provider
from services.tracing import trace
from database import get_database

log = logging.getLogger(__name__)

Purpose = str  # "rating" | "apply_pack" | "cv_parsing"
PURPOSES: tuple[Purpose, ...] = ("rating", "job_chat", "apply_pack", "cv_parsing")
PURPOSE_USER_FIELDS = {
    "rating": ("rating_provider", "rating_model", "rating_model_request"),
    "apply_pack": (
        "apply_pack_provider",
        "apply_pack_model",
        "apply_pack_model_request",
    ),
    "cv_parsing": (
        "cv_parsing_provider",
        "cv_parsing_model",
        "cv_parsing_model_request",
    ),
}
# Job chat has no picker of its own: a user's apply-pack pick covers it, as before.
PURPOSE_USER_FIELDS["job_chat"] = PURPOSE_USER_FIELDS["apply_pack"]
# Set by the Admin override, cleared when the user changes that pick. An assigned model keeps
# working while inactive and is never swapped for the chat "strong" model.
ASSIGNED_FIELD = {
    purpose: fields[0].replace("_provider", "_model_assigned")
    for purpose, fields in PURPOSE_USER_FIELDS.items()
}
PROVIDERS = ("ollama", "openai", "xai", "anthropic", "mistral", "deepseek")


async def seed_default_rating_models(db) -> None:
    """No model names are inserted here. Admin adds every catalog row.
    Only tags old docs that predate `purpose` / `is_default`."""
    await db.rating_models.update_many(
        {"purpose": {"$exists": False}}, {"$set": {"purpose": "rating"}}
    )
    for purpose in PURPOSES:
        if (
            await db.rating_models.count_documents(
                {"purpose": purpose, "is_default": True}
            )
            == 0
        ):
            fallback = await db.rating_models.find_one(
                {"purpose": purpose, "active": True}
            )
            if fallback:
                await db.rating_models.update_one(
                    {"_id": fallback["_id"]}, {"$set": {"is_default": True}}
                )


def _serialize(doc: dict) -> dict:
    return {
        "id": str(doc["_id"]),
        "provider": doc["provider"],
        "model": doc["model"],
        "label": doc.get("label") or doc["model"],
        "purpose": doc.get("purpose", "rating"),
        "active": bool(doc.get("active", True)),
        "is_default": bool(doc.get("is_default", False)),
        "is_backup": bool(doc.get("is_backup", False)),
    }


async def list_models(purpose: Purpose, active_only: bool = False) -> list[dict]:
    db = get_database()
    query: dict = {"purpose": purpose}
    if active_only:
        query["active"] = True
    docs = (
        await db.rating_models.find(query)
        .sort([("provider", 1), ("label", 1)])
        .to_list(length=200)
    )
    if active_only:
        from services.llm import provider_api_key

        off = await disabled_providers()
        docs = [
            d
            for d in docs
            if provider_api_key(normalize_provider(d.get("provider")))
            and normalize_provider(d.get("provider")) not in off
        ]
    return [_serialize(d) for d in docs]


async def get_default_model(purpose: Purpose) -> dict | None:
    """The model "App default" resolves to for this purpose - admin-settable,
    one entry per purpose (see update_model's is_default handling)."""
    db = get_database()
    doc = await db.rating_models.find_one(
        {"purpose": purpose, "is_default": True, "active": True}
    )
    return _serialize(doc) if doc else None


async def get_backup_model(purpose: Purpose) -> dict | None:
    db = get_database()
    doc = await db.rating_models.find_one(
        {"purpose": purpose, "is_backup": True, "active": True}
    )
    return _serialize(doc) if doc else None


async def disabled_providers() -> set[str]:
    """Providers the admin switched off. Absent = on, so nothing changes until used."""
    docs = await get_database().ai_providers.find({"enabled": False}).to_list(length=50)
    return {d["provider"] for d in docs}


# Shown next to a model name in the user picker. Admin can edit or clear them (stored in ai_providers.note).
DEFAULT_PROVIDER_NOTES = {
    "deepseek": "Processed by DeepSeek, servers outside the EU.",
    "xai": "Processed by xAI, servers outside the EU.",
}
NOTE_MAX = 160


def default_provider_note(provider: str) -> str:
    """What a user is told when the admin has not written a note."""
    if provider == "deepseek":
        host = urlparse(settings.deepseek_base_url).hostname
        if host and host != "api.deepseek.com":
            return f"DeepSeek model, processed by {host}."
    return DEFAULT_PROVIDER_NOTES.get(provider, "")


async def provider_notes() -> dict[str, str]:
    """provider -> note a user sees. A note the admin saved (even empty = none) wins over the default."""
    docs = (
        await get_database()
        .ai_providers.find({"note": {"$exists": True}})
        .to_list(length=50)
    )
    saved = {d["provider"]: d.get("note") or "" for d in docs}
    return {p: saved.get(p, default_provider_note(p)) for p in PROVIDERS}


async def set_provider_note(provider: str, note: str) -> dict:
    p = normalize_provider(provider)
    if p not in PROVIDERS:
        raise ValueError("Unknown provider.")
    note = " ".join((note or "").split())
    if len(note) > NOTE_MAX:
        raise ValueError(f"Keep the note under {NOTE_MAX} characters.")
    await get_database().ai_providers.update_one(
        {"provider": p}, {"$set": {"note": note}}, upsert=True
    )
    return {"provider": p, "note": note}


async def provider_status() -> list[dict]:
    """Per provider: has_key (a bool, never the key), enabled, and the data note."""
    from services.llm import provider_api_key

    off = await disabled_providers()
    notes = await provider_notes()
    from services.provider_throttle import get_interval_ms

    intervals = {p: await get_interval_ms(p) for p in PROVIDERS}
    return [
        {
            "provider": p,
            "has_key": bool(provider_api_key(p)),
            "enabled": p not in off and bool(provider_api_key(p)),
            "note": notes[p],
            "note_default": default_provider_note(p),
            "min_interval_ms": intervals[p],
        }
        for p in PROVIDERS
    ]


async def set_provider_enabled(provider: str, enabled: bool) -> dict:
    from services.llm import provider_api_key

    p = normalize_provider(provider)
    if p not in PROVIDERS:
        raise ValueError("Unknown provider.")
    if enabled and not provider_api_key(p):
        raise ValueError("No key in .env for this provider, so it cannot be enabled.")
    await get_database().ai_providers.update_one(
        {"provider": p}, {"$set": {"enabled": enabled}}, upsert=True
    )
    return {"provider": p, "enabled": enabled}


async def get_model(provider: str, model: str, purpose: Purpose) -> dict | None:
    db = get_database()
    p = normalize_provider(provider)
    doc = await db.rating_models.find_one(
        {"provider": p, "model": model, "purpose": purpose}
    ) or await db.rating_models.find_one(
        {"provider": provider, "model": model, "purpose": purpose}
    )
    return _serialize(doc) if doc else None


async def get_default_model_for_provider(provider: str, purpose: Purpose) -> str | None:
    """Fallback for legacy user docs that only ever stored a provider,
    from before Settings let users pick a specific model."""
    db = get_database()
    p = normalize_provider(provider) or provider
    doc = await db.rating_models.find_one(
        {"provider": p, "purpose": purpose, "active": True}
    )
    return doc["model"] if doc else None


async def is_inactive(
    provider: str, model: str, purpose: Purpose | None = None
) -> bool:
    """The catalog has this model switched off, for `purpose` or (None) for any purpose."""
    query: dict = {
        "provider": {"$in": [provider, normalize_provider(provider)]},
        "model": model,
        "active": False,
    }
    if purpose:
        query["purpose"] = purpose
    return await get_database().rating_models.count_documents(query) > 0


async def is_blocked(provider: str, model: str, purpose: Purpose | None = None) -> bool:
    """Switched off or deleted: nothing may call it, whoever named it. A model that was
    never in the catalog (.env, or one Admin assigned by name) is not blocked."""
    if await is_inactive(provider, model, purpose):
        return True
    query: dict = {
        "provider": {"$in": [provider, normalize_provider(provider)]},
        "model": model,
    }
    if purpose:
        query["purpose"] = purpose
    return await get_database().deleted_models.count_documents(query) > 0


async def is_gone(provider: str, model: str, purpose: Purpose) -> bool:
    """Switched off or deleted: no longer something a user can pick."""
    row = await get_model(provider, model, purpose)
    return not (row and row["active"])


def is_assigned(user: dict, purpose: Purpose, provider: str, model: str) -> bool:
    """True when (provider, model) is what Admin assigned to this user."""
    provider_field, model_field, _ = PURPOSE_USER_FIELDS[purpose]
    u = user or {}
    return bool(u.get(ASSIGNED_FIELD[purpose])) and (
        normalize_provider(u.get(provider_field) or ""),
        u.get(model_field),
    ) == (normalize_provider(provider), model)


async def backfill_admin_assigned(db) -> int:
    """Picks saved before ASSIGNED_FIELD existed: a pick that matches an Admin override in the
    audit log is marked assigned. A field already present (True or False) is left alone.
    """
    done = 0
    for purpose in ("rating", "apply_pack", "cv_parsing"):
        provider_field, model_field, _ = PURPOSE_USER_FIELDS[purpose]
        flag = ASSIGNED_FIELD[purpose]
        query = {provider_field: {"$nin": [None, ""]}, flag: {"$exists": False}}
        async for u in db.users.find(
            query, {"email": 1, provider_field: 1, model_field: 1}
        ):
            detail = (
                f"{u.get('email')}: {purpose} {u[provider_field]}/{u.get(model_field)}"
            )
            if await db.admin_log.count_documents(
                {"action": "user_model", "detail": detail}, limit=1
            ):
                await db.users.update_one({"_id": u["_id"]}, {"$set": {flag: True}})
                done += 1
    return done


def _env_name(provider: str, purpose: Purpose) -> str:
    """The model .env would run for this provider when no name is given."""
    home = normalize_provider(settings.rating_provider or settings.llm_provider)
    rating = purpose != "cv_parsing" and provider == home
    return (settings.rating_model if rating else "") or env_model(provider)


async def _usable_env(provider: str, model: str, purpose: Purpose) -> str | None:
    """The .env choice, unless it is switched off or deleted: then an active model of the
    same provider, or None. "" stays "" (= the provider's .env model)."""
    name = model or _env_name(provider, purpose)
    if not name or not await _catalog_or_none(is_blocked(provider, name)):
        return model
    log.warning(
        "[models] .env model %s/%s is switched off or deleted: not used", provider, name
    )
    for p in (purpose, "apply_pack") if purpose == "job_chat" else (purpose,):
        alt = await _catalog_or_none(get_default_model_for_provider(provider, p))
        if alt:
            return alt
    return None


async def env_llm(make: Callable[..., Any]) -> Any:
    """For calls with no user pick (they run the .env model): `make` is get_llm."""
    provider = normalize_provider(settings.llm_provider)
    model = await _usable_env(provider, "", "cv_parsing")
    if model is None:
        raise ModelUnavailableError("cv_parsing", False)
    return make(provider=provider, model=model) if model else make()


async def create_model(
    provider: str,
    model: str,
    label: str,
    purpose: Purpose,
) -> dict:
    db = get_database()
    doc = {
        "provider": normalize_provider(provider) or provider,
        "model": model,
        "label": label or model,
        "purpose": purpose,
        "active": True,
        "is_default": False,
        "created_at": datetime.now(timezone.utc),
    }
    result = await db.rating_models.insert_one(doc)
    await db.deleted_models.delete_many(
        {"provider": doc["provider"], "model": model, "purpose": purpose}
    )
    doc["_id"] = result.inserted_id
    return _serialize(doc)


async def update_model(catalog_id: str, **fields) -> dict | None:
    db = get_database()
    oid = ObjectId(catalog_id)
    updates = {k: v for k, v in fields.items() if v is not None}
    if "provider" in updates:
        updates["provider"] = (
            normalize_provider(updates["provider"]) or updates["provider"]
        )
    if updates:
        existing = await db.rating_models.find_one({"_id": oid})
        if existing and updates.get("is_default"):
            # Only one catalog entry per purpose is ever "the" default.
            await db.rating_models.update_many(
                {"_id": {"$ne": oid}, "purpose": existing["purpose"]},
                {"$set": {"is_default": False}},
            )
            updates["is_backup"] = False
            # A backup must share the default's provider.
            await db.rating_models.update_many(
                {
                    "purpose": existing["purpose"],
                    "is_backup": True,
                    "provider": {
                        "$ne": updates.get("provider") or existing["provider"]
                    },
                },
                {"$set": {"is_backup": False}},
            )
        if existing and updates.get("is_backup"):
            updates["is_default"] = False
            await db.rating_models.update_many(
                {"_id": {"$ne": oid}, "purpose": existing["purpose"]},
                {"$set": {"is_backup": False}},
            )
        await db.rating_models.update_one({"_id": oid}, {"$set": updates})
        # Renaming a row removes the old model from the catalog, like a delete.
        if existing and any(
            updates.get(k, existing[k]) != existing[k] for k in ("provider", "model")
        ):
            await _remember_deleted(existing)
    doc = await db.rating_models.find_one({"_id": oid})
    return _serialize(doc) if doc else None


async def delete_model(catalog_id: str) -> bool:
    db = get_database()
    row = await db.rating_models.find_one_and_delete({"_id": ObjectId(catalog_id)})
    if row:
        await _remember_deleted(row)
    return bool(row)


async def _remember_deleted(row: dict) -> None:
    """A deleted row looks like a model that was never listed: keep its name, so .env,
    chat routing and admin assignments stop using it too."""
    key = {k: row[k] for k in ("provider", "model", "purpose")}
    await get_database().deleted_models.update_one(
        key, {"$set": {"deleted_at": datetime.now(timezone.utc)}}, upsert=True
    )


# ── One model picker for every purpose ─────────────────────────────────────
# Order: the user's pick -> Admin default for that purpose -> .env fallback.
# Job chat uses the "apply_pack" purpose (same writing model as the pack).

PURPOSE_LABELS = {
    "rating": "rating",
    "job_chat": "job chat",
    "apply_pack": "CV + cover",
    "cv_parsing": "CV parsing",
}

_INVALID_MODEL_RE = re.compile(
    r"invalid model|model[_ ]not[_ ]found|unknown model|no such model|model not exist|"
    r"not_found_error.{0,80}\bmodel\b|"
    r"model\b.{0,80}\b(does not exist|not found|not supported|is not available)",
    re.I,
)


def is_invalid_model_error(e: BaseException) -> bool:
    """Provider rejected the model *name* (not a rate limit, outage or bad prompt)."""
    return bool(_INVALID_MODEL_RE.search(str(e)))


BUSY_MESSAGE = "Our AI is busy or unavailable right now. Try again in a few minutes."


def is_rate_limit_error(e: BaseException) -> bool:
    """429 / rate limit that is still failing after the client's own retries."""
    if getattr(e, "status_code", None) == 429:
        return True
    return bool(re.search(r"\b429\b|rate[_ ]limit|too many requests", str(e), re.I))


def is_small_model(name: str) -> bool:
    """True when the model name has a word from settings.reply_check_skip_models (e.g. nano, mini)."""
    low = (name or "").lower()
    return any(
        w.strip().lower() in low
        for w in settings.reply_check_skip_models.split(",")
        if w.strip()
    )


class ModelUnavailableError(ValueError):
    """Safe to show users. The raw provider error is only logged.

    A user who picked a model in Settings is told to pick another. Everyone else (the
    default model failed) gets the plain busy message: they cannot fix it."""

    def __init__(
        self, purpose: Purpose, user_picked: bool = False, *, none_left: bool = False
    ):
        # Job chat has no picker; the user's Settings pick for it is the CV + cover one.
        label = PURPOSE_LABELS.get(
            "apply_pack" if purpose == "job_chat" else purpose, purpose
        )
        super().__init__(
            f"No AI model is available for {label} right now. Please contact support."
            if none_left
            else (
                f"The AI model for {label} isn't available right now. "
                f"Pick another {label} model in Settings, then try again."
                if user_picked
                else BUSY_MESSAGE
            )
        )
        self.purpose = purpose
        self.user_picked = user_picked


class ModelBusyError(ModelUnavailableError):
    """429 that survived the retries and the backup. Always the plain busy message."""

    def __init__(self, purpose: Purpose):
        super().__init__(purpose, user_picked=False)


async def _catalog_or_none(coro):
    # A catalog lookup that fails must not block the .env fallback.
    try:
        return await coro
    except Exception as e:  # DB not connected / transient error
        log.warning("[models] catalog lookup failed: %r", e)
        return None


_env_logged: set = set()


def _env_names() -> list[str]:
    pairs = [
        ("RATING_MODEL", settings.rating_model),
        ("RATING_PROVIDER", settings.rating_provider),
        ("LLM_PROVIDER", settings.llm_provider),
    ]
    return [k for k, v in pairs if v]


async def catalog_default(purpose: Purpose) -> dict | None:
    """The admin default for this purpose if it can really be used: active and
    its provider not switched off. Job chat falls back to the apply-pack default."""
    off = await disabled_providers()
    for p in (purpose, "apply_pack") if purpose == "job_chat" else (purpose,):
        d = await get_default_model(p)
        if d and normalize_provider(d["provider"]) not in off:
            return d
    return None


async def default_source(purpose: Purpose) -> str:
    """ "catalog" when an admin default is usable; "env" when only .env is left."""
    return "catalog" if await _catalog_or_none(catalog_default(purpose)) else "env"


async def lost_pick(user: dict | None, purpose: Purpose) -> str:
    """The provider of the user's OWN pick when it can no longer be used, else "". An
    Admin assignment is not their choice and falls back like the default."""
    provider_field, model_field, _ = PURPOSE_USER_FIELDS[purpose]
    u = user or {}
    provider = normalize_provider(u.get(provider_field) or "")
    model = u.get(model_field)
    if not provider or (model and is_assigned(u, purpose, provider, model)):
        return ""
    if provider in (await _catalog_or_none(disabled_providers()) or set()):
        return provider
    pick_purpose = "apply_pack" if purpose == "job_chat" else purpose
    if model and await _catalog_or_none(is_gone(provider, model, pick_purpose)):
        return provider
    return ""


@trace("model.resolve_chain")
async def resolve_model_chain(user: dict, purpose: Purpose) -> list[tuple[str, str]]:
    """[(provider, model)] in pick order, deduped. model "" = that provider's .env model.
    Order: user pick, admin default, admin backup, then .env only if there is no usable
    admin default (emergency fallback). A user whose own pick is gone only ever gets
    that same company: another one needs their yes first (an empty chain asks)."""
    provider_field, model_field, _ = PURPOSE_USER_FIELDS[purpose]
    off = await _catalog_or_none(disabled_providers()) or set()
    chain: list[tuple[str, str]] = []
    user_provider = (user or {}).get(provider_field)
    if user_provider and normalize_provider(user_provider) not in off:
        provider = normalize_provider(user_provider)
        user_model = (user or {}).get(model_field) or await _catalog_or_none(
            get_default_model_for_provider(user_provider, purpose)
        )
        if not user_model:
            user_model = await _usable_env(provider, "", purpose)
        else:
            pick_purpose = "apply_pack" if purpose == "job_chat" else purpose
            # A user's own pick must be an active catalog row. An Admin assignment may
            # name a model outside the catalog, but not a switched-off or deleted one.
            assigned = is_assigned(user, purpose, provider, user_model)
            check = is_blocked if assigned else is_gone
            if await _catalog_or_none(check(provider, user_model, pick_purpose)):
                log.warning(
                    "[models] %s: %s model %s/%s is switched off or deleted: falling back",
                    purpose,
                    "assigned" if assigned else "picked",
                    provider,
                    user_model,
                )
                user_model = None
        if user_model is not None:
            chain.append((provider, user_model))
    default = await _catalog_or_none(catalog_default(purpose))
    if default:
        chain.append((normalize_provider(default["provider"]), default["model"]))
        backup = await _catalog_or_none(get_backup_model(purpose))
        if backup and normalize_provider(backup["provider"]) == normalize_provider(
            default["provider"]
        ):
            chain.append((normalize_provider(backup["provider"]), backup["model"]))
        if purpose not in _env_logged and _env_names():
            _env_logged.add(purpose)
            log.info(
                "[models] %s has an admin default, so these .env settings are unused: %s",
                purpose,
                ", ".join(_env_names()),
            )
    else:
        if purpose not in _env_logged:
            _env_logged.add(purpose)
            log.warning(
                "[models] no admin default for %s: using the .env emergency fallback. "
                "Set a default in Admin > AI models.",
                purpose,
            )
        if purpose == "cv_parsing":
            env = (normalize_provider(settings.llm_provider), "")
        else:
            env = (
                normalize_provider(settings.rating_provider or settings.llm_provider),
                settings.rating_model or "",
            )
        if env[0] not in off:
            model = await _usable_env(*env, purpose)
            if model is not None:
                chain.append((env[0], model))
    company = await lost_pick(user, purpose)
    if company:  # same company first; never another one without asking
        if not any(c[0] == company for c in chain) and company not in off:
            other = await _catalog_or_none(
                get_default_model_for_provider(company, purpose)
            )
            if other:
                chain.insert(0, (company, other))
        chain = [c for c in chain if c[0] == company]
    seen: set = set()
    return [c for c in chain if not (c in seen or seen.add(c))]


def env_model(provider: str) -> str:
    """The model name .env sets for a provider (emergency fallback names only)."""
    return {
        "ollama": settings.ollama_model,
        "openai": settings.openai_model,
        "xai": settings.xai_model or settings.grok_model,
        "mistral": settings.mistral_model,
        "deepseek": settings.deepseek_model,
        "anthropic": settings.anthropic_model,
    }.get(provider, "")


async def chosen_model(user: dict, purpose: Purpose) -> tuple[str, str]:
    """(provider, model name) a call for this user would really use. ("", "") if none."""
    chain = await resolve_model_chain(user or {}, purpose)
    if not chain:
        return "", ""
    provider, model = chain[0]
    return provider, model or _env_name(provider, purpose)


def _model_name(llm: Any, fallback: str = "") -> str:
    return str(
        getattr(llm, "model", None)
        or getattr(llm, "model_name", None)
        or fallback
        or "unknown"
    )


def _tag_model(result: Any, name: str) -> Any:
    """Write the answering model on the reply, so billing uses it (ai_usage)."""
    msg = result.get("raw") if isinstance(result, dict) else result
    meta = getattr(msg, "response_metadata", None)
    if isinstance(meta, dict) and name != "unknown":
        meta["jr_model"] = name
    return result


class ModelFallbackLLM:
    """The picked model plus at most one backup from the SAME provider, used
    only when the provider rejects the model name. Sticky for this run: after
    one rejection later calls go straight to the backup. Never changes
    provider, so user data only reaches the provider that was picked."""

    def __init__(
        self,
        primary: Any,
        backup: Any,
        purpose: Purpose,
        state: dict | None = None,
        user_picked: bool = False,
        user: dict | None = None,
        provider: str = "",
    ):
        self._provider = provider
        self._primary = primary
        self._backup = backup
        self._purpose = purpose
        # names are kept here: a structured-output wrapper has no model attribute
        self._state = (
            state
            if state is not None
            else {
                "backup": False,
                "names": (
                    _model_name(primary),
                    _model_name(backup) if backup is not None else "",
                ),
            }
        )
        self._user_picked = user_picked
        self._user = user

    def _fail(self, kind: str) -> ModelUnavailableError:
        if kind == "busy":
            return ModelBusyError(self._purpose)
        return ModelUnavailableError(self._purpose, self._user_picked)

    async def _alert(self, kind: str, e: BaseException) -> None:
        """One admin-visible event per run. Never raises, never charges anyone."""
        if self._state.get("alerted"):
            return
        self._state["alerted"] = True
        try:
            from services import ai_events

            which = "picked" if self._user_picked else "default"
            await ai_events.log_event(
                "ai_failure",
                operation=self._purpose,
                user=self._user,
                provider=self._provider,
                model=_model_name(self._active),
                detail=f"{which} model {'rate limited (429)' if kind == 'busy' else 'rejected'}: {ai_events.brief(e)}",
            )
        except Exception:  # logging must never turn a handled failure into a crash
            pass

    @property
    def _active(self) -> Any:
        return (
            self._backup
            if self._state["backup"] and self._backup is not None
            else self._primary
        )

    @property
    def used_model(self) -> str:
        """The model that answers now: the backup once it has taken over."""
        return self._state["names"][1 if self._state["backup"] else 0]

    def model_copy(self, **kwargs: Any) -> "ModelFallbackLLM":
        """apply_pack.cold() copies the model; keep the fallback around the copy."""

        def copy(llm: Any) -> Any:
            fn = getattr(llm, "model_copy", None)
            return fn(**kwargs) if fn else llm

        return ModelFallbackLLM(
            copy(self._primary),
            copy(self._backup),
            self._purpose,
            self._state,
            self._user_picked,
            self._user,
            self._provider,
        )

    def __getattr__(self, name: str) -> Any:  # model, model_name, ...
        return getattr(self._active, name)

    def with_structured_output(self, schema: Any, **kwargs: Any) -> "ModelFallbackLLM":
        return ModelFallbackLLM(
            self._primary.with_structured_output(schema, **kwargs),
            (
                self._backup.with_structured_output(schema, **kwargs)
                if self._backup is not None
                else None
            ),
            self._purpose,
            self._state,
            self._user_picked,
            self._user,
            self._provider,
        )

    async def _call(self, llm: Any, *args: Any, **kwargs: Any) -> Any:
        """One model call: wait for this provider's turn; on a 429 that carries Retry-After
        (up to 30 s) wait that long and try once more."""
        from services import provider_throttle as pt

        await pt.wait_turn(self._provider)
        try:
            return await llm.ainvoke(*args, **kwargs)
        except Exception as e:
            ra = pt.retry_after_s(e) if is_rate_limit_error(e) else None
            if ra is None or ra > pt.MAX_RETRY_AFTER_S:
                raise
            log.warning(
                "[models] %s asked to wait %.1fs, retrying once", self._provider, ra
            )
            await pt.back_off(self._provider, ra)
            await pt.wait_turn(self._provider)
            return await llm.ainvoke(*args, **kwargs)

    async def ainvoke(self, *args: Any, **kwargs: Any) -> Any:
        use_backup = self._state["backup"] and self._backup is not None
        try:
            name = self._state["names"][1 if use_backup else 0]
            return _tag_model(await self._call(self._active, *args, **kwargs), name)
        except Exception as e:
            kind = _failure_kind(e)
            if kind is None:
                raise
            log.warning(
                "[models] %s model %s (%s): %s",
                self._purpose,
                "rate limited" if kind == "busy" else "rejected",
                _model_name(self._active),
                e,
            )
            if use_backup or self._backup is None:
                await self._alert(kind, e)
                raise self._fail(kind) from e
        self._state["backup"] = True
        log.warning(
            "[models] %s: retrying once with %s",
            self._purpose,
            _model_name(self._backup),
        )
        try:
            result = await self._call(self._backup, *args, **kwargs)
            return _tag_model(result, self._state["names"][1])
        except Exception as e:
            kind = _failure_kind(e)
            if kind is not None:
                log.warning("[models] %s backup failed too: %s", self._purpose, e)
                await self._alert(kind, e)
                raise self._fail(kind) from e
            raise


def _failure_kind(e: BaseException) -> str | None:
    if is_invalid_model_error(e):
        return "invalid"
    if is_rate_limit_error(e):
        return "busy"
    return None


@dataclass
class PickedModel:
    llm: ModelFallbackLLM
    provider: str
    model: str


@trace("model.pick_llm")
async def pick_llm(
    user: dict, purpose: Purpose, make: Callable[..., Any]
) -> PickedModel:
    """Shared by CV parsing, rating, apply pack and job chat. `make` is the
    caller's factory (get_llm / get_rating_llm), passed in so each keeps its
    own temperature and retry settings."""
    chain = await resolve_model_chain(user or {}, purpose)
    if not chain:  # nothing left, or only another company: ask the user to pick
        lost = await lost_pick(user, purpose)
        raise ModelUnavailableError(purpose, bool(lost), none_left=not lost)
    provider, model = chain[0]
    provider_field, model_field, _ = PURPOSE_USER_FIELDS[purpose]
    # False when the pick was dropped (switched off) and the default runs instead.
    user_picked = bool((user or {}).get(provider_field)) and chain[0] == (
        normalize_provider(user[provider_field]),
        user.get(model_field) or model,
    )
    who = {"_id": (user or {}).get("_id"), "email": (user or {}).get("email", "")}
    try:
        primary = make(provider=provider, model=model or None)
    except Exception as e:  # e.g. no API key for that provider
        log.warning(
            "[models] cannot build %s model %s/%s: %r", purpose, provider, model, e
        )
        raise ModelUnavailableError(purpose, user_picked) from e
    name = _model_name(primary, model)
    backup = None
    for p, m in chain[1:]:
        if p != provider:
            continue  # never send user data to a provider nobody picked
        try:
            candidate = make(provider=p, model=m or None)
        except Exception:
            continue
        if _model_name(candidate, m) != name:
            backup = candidate
            break
    return PickedModel(
        ModelFallbackLLM(primary, backup, purpose, None, user_picked, who, provider),
        provider,
        name,
    )


@trace("admin.test_model", "tool")
async def probe_model(provider: str, model: str) -> dict:
    """Admin "Test model": one tiny call, no user data. Error text is a short
    category; the raw provider error goes to the logs."""
    import asyncio

    from langchain_core.messages import HumanMessage

    from services.llm import _make_llm

    import time

    from services.tracing import redact

    prompt = "Reply with OK."
    sent = {"provider": provider, "model": model, "prompt": prompt}
    t0 = time.monotonic()
    try:
        llm = _make_llm(
            normalize_provider(provider), model, temperature=0.0, max_retries=0
        )
        msg = await asyncio.wait_for(llm.ainvoke([HumanMessage(content=prompt)]), 30)
        meta = getattr(msg, "usage_metadata", None) or {}
        text = msg.content if isinstance(msg.content, str) else str(msg.content)
        return {
            "ok": True,
            "status": "ok",
            "error": "",
            "sent": sent,
            "received": {
                "text": redact(text, 300),
                "tokens_in": meta.get("input_tokens"),
                "tokens_out": meta.get("output_tokens"),
                "ms": int((time.monotonic() - t0) * 1000),
            },
        }
    except Exception as e:
        log.warning("[models] test %s/%s failed: %r", provider, model, e)
        if is_invalid_model_error(e):
            status, reason = (
                "invalid_model",
                "The provider does not know this model name.",
            )
        elif is_rate_limit_error(e):
            status, reason = (
                "rate_limited",
                "The provider is rate limiting this key (429).",
            )
        elif isinstance(e, asyncio.TimeoutError):
            status, reason = "timeout", "No answer within 30 seconds."
        elif "api key" in str(e).lower() or "api_key" in str(e).lower():
            status, reason = "no_key", "No API key configured for this provider."
        else:
            status, reason = "failed", "The call failed. See the server logs."
        return {
            "ok": False,
            "status": status,
            "error": reason,
            "sent": sent,
            "received": {
                "text": "",
                "error": redact(f"{type(e).__name__}: {e}"),
                "ms": int((time.monotonic() - t0) * 1000),
            },
        }
