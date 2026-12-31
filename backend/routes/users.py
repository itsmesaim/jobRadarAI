"""
User preference routes.

PATCH /users/preferences , set locations, role, job types, skills, constraints
GET   /users/preferences , get current preferences
"""

"""
Skill override routes, candidate knowledge memory system.

POST /users/skill-overrides       , add or update a skill override
GET  /users/skill-overrides       , list all overrides
DELETE /users/skill-overrides/{skill}, remove a specific override

Also adds about_me to UserPreferences.
"""
import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Literal

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field

from config import settings
from core.rate_limit import enforce_rate_limit
from core.security import verify_password
from database import get_database
from deps import get_current_user, is_admin_user
from models.user import DataResetRequest, DeleteAccountRequest
from services.ats_boards_crawler import check_board
from services.cv_parser import flatten_skills
from services.email import send_model_request_admin_email, smtp_configured
from services.data_reset import (
    STALE_SECONDS,
    jobs_holding,
    may_reset_at,
    reset_user_data,
    something_running,
    split_job,
)
from services.limits import claim_task, credit_hold, get_user_usage, release_task
from services.ai_models import (
    ASSIGNED_FIELD,
    PURPOSE_USER_FIELDS,
    PURPOSES,
    get_model,
    list_models,
)
from services.calibration import (
    MIN_FEEDBACK_FOR_CALIBRATION,
    regenerate_calibration_notes,
)
from services.cv_latex_boilerplate import (
    LINK_KEYS,
    clean_link,
    custom_template_error,
    cv_links,
    links_of,
)
from services.countries import canonical_country
from services.markets import MAX_MARKETS, Market, dropped_from_legacy, markets_of
from services.job_filters import not_level_hidden
from services.settings_limits import city_problem, contact_problem, settings_problem
from services.text_cleanup import clean_candidate_text
from services.user_time import is_timezone
from routes.crawler import get_apply_soon_count, get_stale_followup_jobs
from services.job_age import age_prefs
from services.erasure import erase_user_data

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/users", tags=["users"])


class WorkMode(BaseModel):
    remote: bool = True
    hybrid: bool = True
    onsite: bool = False


class UserPreferences(BaseModel):
    # None on the fields below means "leave what is saved" (an older open tab).
    markets: list[Market] | None = Field(None, max_length=MAX_MARKETS)
    switching_from: str | None = Field(None, max_length=100)
    switching_to: str | None = Field(None, max_length=100)
    experience_level: (
        Literal["intern", "graduate", "junior", "mid", "senior"] | None
    ) = None
    # Score the best new jobs after a search. None = leave what is saved.
    auto_score: bool | None = None
    # Job ageing, in days. None = leave what is saved.
    job_tag_days: int | None = Field(None, ge=1, le=365)
    job_old_days: int | None = Field(None, ge=1, le=365)
    followup_days: int | None = Field(None, ge=1, le=365)
    saved_followup_days: int | None = Field(None, ge=1, le=365)
    link_linkedin: str | None = Field(None, max_length=300)
    link_github: str | None = Field(None, max_length=300)
    link_website: str | None = Field(None, max_length=300)
    # Printed at the top of a CV. The name is the account's name too.
    name: str | None = None
    cv_location: str | None = None
    primary_role: str = ""
    secondary_roles: list[str] = []
    use_salary_in_rating: bool = False  # opt-in: rating may weigh min_salary
    key_skills: list[str] = []
    nationality: str = ""
    visa_status: str = ""
    work_authorization: str = ""
    avoid_industries: list[str] = []
    work_mode: WorkMode = WorkMode()
    # Capped: both go into every rating prompt.
    about_me: str = ""  # user's notes, CV parse never writes it
    about_me_from_cv: str = ""  # CV summary, set on upload
    showcase_projects: list[str] = (
        []
    )  # flagship work to lead tailored CVs, any user's list
    email_reminders_enabled: bool = True  # daily high-score apply nudges via SMTP
    reminder_hours: list[int] = (
        []
    )  # local hours (0-23) to send reminders; [] = app default (see job_reminders.py)
    timezone: str = ""  # IANA tz; empty = UTC until they pick one in Settings
    # "" = app default. Otherwise must match an active entry in the
    # admin-managed AI model catalog (services/ai_models.py), validated in
    # update_preferences below, not via a fixed Literal, since admin can
    # add/remove models without a code change.
    rating_provider: str = ""
    rating_model: str = ""
    apply_pack_provider: str = ""
    apply_pack_model: str = ""
    # Same idea, for the model that parses an uploaded CV into structured JSON.
    cv_parsing_provider: str = ""
    cv_parsing_model: str = ""
    # CV PDF look: slate | classic | compact | technical (+ optional section toggles/order).
    cv_template_preset: str = "slate"
    cv_sections: dict = {}
    # Company career boards: URLs or "greenhouse:stripe" / "ashby:openai" / "lever:slug".
    ats_boards: list[str] = []


class SkillOverride(BaseModel):
    skill: str  # key e.g. "plotly"
    context: str  # candidate's description e.g. "used in BEng for ML visualisation"


def _normalize_cv_preset(value: str | None) -> str:
    p = (value or "slate").strip().lower()
    return p if p in ("slate", "classic", "compact", "technical") else "slate"


@router.get("/cv-templates")
async def list_cv_templates(user=Depends(get_current_user)):
    """The built-in ATS-safe templates, which one is selected, and whether a custom one is saved."""
    from services.cv_preview import TEMPLATES

    structured = (user.get("cv") or {}).get("structured") or {}
    return {
        "templates": TEMPLATES,
        "selected": _normalize_cv_preset(user.get("cv_template_preset")),
        "has_custom": bool((user.get("cv_latex_template") or "").strip()),
        "custom_name": user.get("cv_latex_template_name") or "",
        "has_cv": bool(structured.get("experience") or structured.get("summary")),
    }


@router.get("/cv-preview")
async def cv_preview(
    request: Request, preset: str = "slate", user=Depends(get_current_user)
):
    """Page 1 of the user's own CV rendered in a template, as a PNG. Nothing is saved."""
    import asyncio

    from fastapi.responses import Response

    from services.cv_preview import render_preview
    from services.pdf_compile import PdfBusyError, PdfCompileError

    enforce_rate_limit(request, "cv_preview", ident=str(user["_id"]))
    try:
        png, sample = await asyncio.to_thread(
            render_preview, user, preset.strip().lower()
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except PdfBusyError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except PdfCompileError as exc:
        logger.warning("CV preview failed (%s): %s", preset, exc)
        raise HTTPException(
            status_code=500,
            detail=exc.public or "Could not draw the preview. Try again.",
        )
    return Response(
        content=png,
        media_type="image/png",
        headers={
            "Cache-Control": "no-store",  # a deleted CV must not stay in the browser
            "X-Preview-Sample": "true" if sample else "false",
            "Access-Control-Expose-Headers": "X-Preview-Sample",
        },
    )


class TimezoneDefault(BaseModel):
    timezone: str = Field(..., max_length=64)


@router.post("/timezone-default", status_code=status.HTTP_204_NO_CONTENT)
async def timezone_default(payload: TimezoneDefault, user=Depends(get_current_user)):
    """The browser's zone, for a user who has none. The filter in the update is
    what keeps a saved one, even against a save running at the same moment."""
    if not is_timezone(payload.timezone):
        raise HTTPException(status_code=422, detail="Unknown timezone.")
    await get_database().users.update_one(
        {"_id": ObjectId(user["_id"]), "timezone": {"$in": [None, ""]}},
        {"$set": {"timezone": payload.timezone}},
    )


# ── Preferences ───────────────────────────────────────────────────────────────


@router.patch("/preferences")
async def update_preferences(
    payload: UserPreferences, request: Request, user=Depends(get_current_user)
):
    enforce_rate_limit(request, "prefs_save", ident=str(user["_id"]))
    db = get_database()
    prefs = payload.model_dump()
    # Only what was sent is saved. A field left out is not "empty it": two saves at once,
    # or a page that has not loaded the rest, must not clear the other lists.
    given = set(payload.model_fields_set)
    for purpose in ("rating", "apply_pack", "cv_parsing"):
        if f"{purpose}_provider" in given:
            given.add(f"{purpose}_model")
    for key, field in UserPreferences.model_fields.items():
        if key not in given and field.default is not None and user.get(key) is not None:
            prefs[key] = user[key]
    # Text saved before the cap may be sent back unchanged, never made longer.
    for field in ("about_me", "about_me_from_cv"):
        if len(prefs[field]) > 5000 and prefs[field] != user.get(field):
            raise HTTPException(
                status_code=422, detail="Notes must be 5000 characters or fewer."
            )

    if problem := settings_problem({k: prefs[k] for k in given if k in prefs}, user):
        raise HTTPException(status_code=422, detail=problem)

    shown = contact_of(user)
    contact = {
        key: prefs[field].strip()
        for key, field in (("name", "name"), ("location", "cv_location"))
        if prefs[field] is not None and prefs[field].strip() != shown[key]
    }
    if problem := contact_problem(contact):
        raise HTTPException(status_code=422, detail=problem)

    if prefs["markets"] is not None:
        if problem := city_problem(prefs["markets"], markets_of(user)):
            raise HTTPException(status_code=422, detail=problem)
        # A country already saved may be sent back unchanged; a new one must be on the list.
        kept = {m.get("country") for m in markets_of(user)}
        for card in prefs["markets"]:
            real = canonical_country(card["country"])
            if real:
                card["country"] = real
            elif card["country"] not in kept:
                raise HTTPException(
                    status_code=422,
                    detail=f'"{card["country"]}" is not a country we know. Pick one from the list.',
                )

    async def _validate_model_choice(provider_key: str, model_key: str, purpose: str):
        if (prefs[provider_key], prefs[model_key]) == (
            user.get(provider_key) or "",
            user.get(model_key) or "",
        ):
            return  # sent back as saved: a model that left the catalog must not block a save
        if prefs[provider_key]:
            catalog_entry = await get_model(
                prefs[provider_key], prefs[model_key], purpose
            )
            if not catalog_entry or not catalog_entry["active"]:
                raise HTTPException(
                    status_code=400,
                    detail="Unknown or inactive model. Refresh Settings and try again.",
                )
        else:
            prefs[model_key] = ""

    await _validate_model_choice("rating_provider", "rating_model", "rating")
    await _validate_model_choice(
        "apply_pack_provider", "apply_pack_model", "apply_pack"
    )
    await _validate_model_choice(
        "cv_parsing_provider", "cv_parsing_model", "cv_parsing"
    )

    reminder_hours = sorted({h for h in prefs["reminder_hours"] if 0 <= h <= 23})

    updates = {
        "primary_role": prefs["primary_role"],
        "secondary_roles": prefs["secondary_roles"],
        "use_salary_in_rating": prefs["use_salary_in_rating"],
        "key_skills": prefs["key_skills"],
        "nationality": prefs["nationality"],
        "visa_status": prefs["visa_status"],
        "work_authorization": prefs["work_authorization"],
        "avoid_industries": prefs["avoid_industries"],
        "work_mode": prefs["work_mode"],
        "about_me": prefs["about_me"],
        "about_me_from_cv": prefs.get("about_me_from_cv", ""),
        "showcase_projects": [
            p.strip() for p in (prefs.get("showcase_projects") or []) if str(p).strip()
        ],
        "email_reminders_enabled": prefs["email_reminders_enabled"],
        "reminder_hours": reminder_hours,
        "timezone": prefs["timezone"],
        "rating_provider": prefs["rating_provider"],
        "rating_model": prefs["rating_model"],
        "apply_pack_provider": prefs["apply_pack_provider"],
        "apply_pack_model": prefs["apply_pack_model"],
        "cv_parsing_provider": prefs["cv_parsing_provider"],
        "cv_parsing_model": prefs["cv_parsing_model"],
        "cv_template_preset": _normalize_cv_preset(prefs.get("cv_template_preset")),
        "cv_sections": prefs.get("cv_sections") or {},
        "ats_boards": [
            s.strip()
            for s in (prefs.get("ats_boards") or [])
            if isinstance(s, str) and s.strip()
        ],
    }
    if "work_mode" not in given and not user.get("work_mode"):
        del updates["work_mode"]  # a default nobody picked must not become their choice
    for key in (
        "markets", "switching_from", "switching_to", "experience_level", "auto_score",
    ):  # fmt: skip
        if prefs[key] is not None:
            updates[key] = prefs[key]
    age_keys = ("job_tag_days", "job_old_days", "followup_days", "saved_followup_days")
    for key in age_keys:
        if prefs[key] is not None:
            updates[key] = prefs[key]
    if any(prefs[k] is not None for k in age_keys):
        merged, before = age_prefs({**user, **updates}), age_prefs(user)
        changed = (merged["tag"], merged["old"]) != (before["tag"], before["old"])
        if changed and merged["tag"] >= merged["old"]:
            raise HTTPException(
                status_code=422,
                detail="Tag jobs as old before you move them to Old jobs: the first number must be smaller.",
            )
    # Store only what differs from the CV, so untouched links follow new uploads.
    sent = {k: prefs[f"link_{k}"] for k in LINK_KEYS if prefs[f"link_{k}"] is not None}
    if sent:
        links, from_cv = dict(user.get("links") or {}), cv_links(user)
        for key, value in sent.items():
            url = clean_link(value)
            if value.strip() and not url:
                raise HTTPException(
                    status_code=422, detail=f"That {key} address does not look right."
                )
            if url == from_cv[key]:
                links.pop(key, None)
            else:
                links[key] = url
        updates["links"] = links
    # Switching provider sends the user's CV/job data to a different company,
    # record when they last consented to that (surfaced as a confirm popup in
    # Settings before this request is even sent). Picking a different model
    # within the SAME provider doesn't need re-consent, and this also clears
    # any earlier admin-granted override automatically, the self-service
    # "revert off an admin override" path, no special case.
    if prefs["rating_provider"] != user.get("rating_provider", ""):
        updates["rating_provider_consent_at"] = datetime.now(timezone.utc)
    if prefs["apply_pack_provider"] != user.get("apply_pack_provider", ""):
        updates["apply_pack_provider_consent_at"] = datetime.now(timezone.utc)
    if prefs["cv_parsing_provider"] != user.get("cv_parsing_provider", ""):
        updates["cv_parsing_provider_consent_at"] = datetime.now(timezone.utc)

    for purpose in ("rating", "apply_pack", "cv_parsing"):
        pair = (f"{purpose}_provider", f"{purpose}_model")
        if any(prefs[k] != (user.get(k) or "") for k in pair):
            updates[ASSIGNED_FIELD[purpose]] = False  # now the user's own pick

    updates = {
        k: v
        for k, v in updates.items()
        if k in given or k not in UserPreferences.model_fields
    }
    for key, value in contact.items():
        updates[f"contact_edits.{key}"] = value  # put back when a new CV is read
        if (user.get("cv") or {}).get("structured"):
            updates[f"cv.structured.{key}"] = value
    if "name" in contact:
        updates["name"] = contact["name"]
    if updates:
        await db.users.update_one({"_id": ObjectId(user["_id"])}, {"$set": updates})
    return {"message": "Preferences updated.", "preferences": prefs}


class NotesText(BaseModel):
    text: str = Field(..., max_length=5000)


@router.post("/notes/tidy")
async def tidy_notes(
    payload: NotesText, request: Request, user=Depends(get_current_user)
):
    """A rewrite to preview. Nothing is saved until the user accepts and saves."""
    enforce_rate_limit(request, "prefs_save", ident=str(user["_id"]))
    async with credit_hold(user, "tidy") as hold:
        if not hold.ok:
            raise HTTPException(status_code=429, detail=hold.message)
        text = await clean_candidate_text(
            payload.text, "candidate career summary", user_id=str(user["_id"])
        )
    return {"text": text}


class BoardEntry(BaseModel):
    entry: str = Field(..., max_length=300)


@router.post("/ats-boards/check")
async def check_ats_board(
    payload: BoardEntry, request: Request, user=Depends(get_current_user)
):
    enforce_rate_limit(request, "fetch_url", ident=str(user["_id"]))
    ok, openings, message = await check_board(payload.entry)
    return {"ok": ok, "openings": openings, "message": message}


@router.get("/faq")
async def get_faq(q: str = "", user=Depends(get_current_user)):
    """Product FAQ list, or RAG-ranked answers when ?q= is set.

    FAQ answers are canned corpus text (no LLM / no token burn).
    """
    from services.faq_rag import (
        answer_from_faq,
        list_faq,
        retrieve_faq,
        sanitize_faq_query,
    )

    q = sanitize_faq_query(q)
    if q:
        ans = answer_from_faq(q)
        hits = retrieve_faq(q, k=5)
        return {
            "query": q,
            "answer": ans,
            "hits": [
                {"id": h["id"], "question": h["question"], "answer": h["answer"]}
                for h in hits
            ],
            "items": list_faq(),
            "model": "none",
            "note": "FAQ uses curated RAG answers only - no chat model.",
        }
    return {"items": list_faq(), "model": "none"}


LEVELS = ("intern", "graduate", "junior", "mid", "senior")
OLD_LEVELS = {"entry": "junior", "lead": "senior"}  # names we used to accept


def clean_level(value) -> str:
    """A saved level the save accepts. Old names map over; empty or unknown becomes mid."""
    v = value.strip().lower() if isinstance(value, str) else ""
    v = OLD_LEVELS.get(v, v)
    return v if v in LEVELS else "mid"


def _text(user: dict, key: str) -> str:
    v = user.get(key)
    return v if isinstance(v, str) else ""


def _items(user: dict, key: str) -> list:
    v = user.get(key)
    return v if isinstance(v, list) else []


def contact_of(user: dict) -> dict[str, str]:
    """The name and location at the top of this user's CV. Before there is a CV: the
    account's name, and a location typed in Settings."""
    typed = user.get("contact_edits") or {}
    cv = (user.get("cv") or {}).get("structured") or {}
    return {
        "name": str(cv.get("name") or typed.get("name") or user.get("name") or ""),
        "location": str(
            (cv.get("location") if cv else typed.get("location")) or ""
        ).strip(),
    }


@router.get("/preferences")
async def get_preferences(user=Depends(get_current_user)):
    """Everything here goes straight back to PATCH when one row is saved, so an old saved value
    the PATCH model would refuse (a retired level, null, out of range) is cleaned on the way out.
    """
    return {
        "markets": markets_of(user),
        "locations_left_out": dropped_from_legacy(user),
        **{f"link_{key}": url for key, url in links_of(user).items()},
        "switching_from": _text(user, "switching_from"),
        "switching_to": _text(user, "switching_to"),
        "name": contact_of(user)["name"],
        "cv_location": contact_of(user)["location"],
        "primary_role": _text(user, "primary_role"),
        "secondary_roles": _items(user, "secondary_roles"),
        "job_tag_days": age_prefs(user)["tag"],
        "job_old_days": age_prefs(user)["old"],
        "followup_days": age_prefs(user)["followup"],
        "saved_followup_days": age_prefs(user)["saved"],
        "use_salary_in_rating": bool(user.get("use_salary_in_rating", False)),
        "auto_score": bool(user.get("auto_score", True)),
        "key_skills": _items(user, "key_skills"),
        "experience_level": clean_level(user.get("experience_level")),
        "nationality": _text(user, "nationality"),
        "visa_status": _text(user, "visa_status"),
        "work_authorization": _text(user, "work_authorization"),
        "avoid_industries": _items(user, "avoid_industries"),
        "work_mode": user.get("work_mode")
        or {"remote": True, "hybrid": True, "onsite": False},
        "about_me": _text(user, "about_me"),
        "about_me_from_cv": _text(user, "about_me_from_cv"),
        "showcase_projects": _items(user, "showcase_projects"),
        "email_reminders_enabled": user.get("email_reminders_enabled", True),
        "reminder_hours": _items(user, "reminder_hours"),
        "timezone": _text(user, "timezone"),
        "rating_provider": _text(user, "rating_provider"),
        "rating_model": _text(user, "rating_model"),
        "rating_model_request": user.get("rating_model_request"),
        "apply_pack_provider": _text(user, "apply_pack_provider"),
        "apply_pack_model": _text(user, "apply_pack_model"),
        "apply_pack_model_request": user.get("apply_pack_model_request"),
        "cv_parsing_provider": _text(user, "cv_parsing_provider"),
        "cv_parsing_model": _text(user, "cv_parsing_model"),
        "cv_parsing_model_request": user.get("cv_parsing_model_request"),
        "calibration_notes": user.get("calibration_notes", ""),
        "calibration_notes_updated_at": user.get("calibration_notes_updated_at"),
        "calibration_notes_source_count": user.get("calibration_notes_source_count", 0),
        "cv_template_preset": user.get("cv_template_preset", "slate") or "slate",
        "cv_sections": user.get("cv_sections") or {},
        "ats_boards": user.get("ats_boards") or [],
    }


@router.post("/calibration-notes/regenerate")
async def regenerate_calibration_notes_now(user=Depends(get_current_user)):
    """Manual "refresh now", re-summarizes ALL of the user's existing
    rating-feedback history immediately, instead of waiting for their next
    feedback submission to trigger it (see services/calibration.py)."""
    notes = await regenerate_calibration_notes(str(user["_id"]))
    if notes is None:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Not enough feedback yet, leave at least "
                f"{MIN_FEEDBACK_FOR_CALIBRATION} ratings feedback comments/stars first."
            ),
        )
    return {"calibration_notes": notes}


@router.get("/ai-models")
async def get_available_ai_models(
    purpose: Literal["rating", "apply_pack", "cv_parsing"] = "rating",
    user=Depends(get_current_user),
):
    """Active catalog entries for a Settings picker (admin-managed, see
    routes/admin.py ai-models CRUD)."""
    models = await list_models(purpose, active_only=True)
    from services import ai_credits
    from services.ai_models import provider_notes

    notes = await provider_notes()
    for m in models:
        m["data_note"] = notes.get(m["provider"], "")

    op = {"apply_pack": "pack", "rating": "rating"}.get(purpose)
    for (
        m
    ) in (
        models
    ):  # what one use costs on this model, from its real price (no price is shown, only credits)
        est = (
            await ai_credits.estimate_credits(op, m["provider"], m["model"])
            if op
            else None
        )
        m["est_credits"] = est["credits"] if est else None
    chosen = None
    if (
        op
    ):  # what this user's next call would really use, so the page can say "about N credits" first
        from services.ai_models import chosen_model

        p, mdl = await chosen_model(user, purpose)
        est = await ai_credits.estimate_credits(op, p, mdl) if mdl else None
        chosen = {
            "provider": p,
            "model": mdl,
            "est_credits": est["credits"] if est else None,
        }
    from services.ai_models import chosen_model, lost_pick

    replaced = None
    if await lost_pick(user, purpose):  # their choice is gone: say what runs instead
        replaced = {"now": (await chosen_model(user, purpose))[1]}
    return {"models": models, "chosen": chosen, "replaced": replaced}


@router.get("/cv-latex-template")
async def get_cv_latex_template(user=Depends(get_current_user)):
    return {
        "has_custom": bool((user.get("cv_latex_template") or "").strip()),
        # Why it is not being used, if a check added since it was saved refuses it.
        # Why it is not being used, if a check added since it was saved refuses it.
        "error": custom_template_error(user),
        "name": user.get("cv_latex_template_name") or "",
        "updated_at": user.get("cv_latex_template_updated_at"),
        # Do not echo full tex in list views; client fetches sample separately.
        "preview": (
            ((user.get("cv_latex_template") or "")[:400] + "…")
            if (user.get("cv_latex_template") or "").strip()
            else ""
        ),
    }


@router.get("/cv-latex-template/sample")
async def download_sample_cv_latex(user=Depends(get_current_user)):
    from pathlib import Path
    from fastapi.responses import PlainTextResponse

    path = (
        Path(__file__).resolve().parent.parent / "data" / "cv_templates" / "sample.tex"
    )
    if not path.exists():
        raise HTTPException(status_code=404, detail="Sample template missing.")
    return PlainTextResponse(
        path.read_text(encoding="utf-8"),
        media_type="application/x-tex",
        headers={
            "Content-Disposition": 'attachment; filename="jobradar-sample-cv.tex"'
        },
    )


@router.put("/cv-latex-template")
async def put_cv_latex_template(
    request: Request,
    user=Depends(get_current_user),
):
    """Upload or paste a custom .tex template. Validated against shell-escape."""
    from services.latex_template_safe import sanitize_and_validate_latex

    enforce_rate_limit(request, "cv_upload")
    content_type = (request.headers.get("content-type") or "").lower()
    name = "custom.tex"
    raw: bytes | str
    if "multipart/form-data" in content_type:
        form = await request.form()
        upload = form.get("file")
        if upload is None:
            raise HTTPException(status_code=400, detail="file is required.")
        raw = await upload.read()  # type: ignore[attr-defined]
        name = getattr(upload, "filename", None) or name
    else:
        body = await request.json()
        raw = body.get("tex") or ""
        name = (body.get("name") or name).strip() or name

    try:
        tex = sanitize_and_validate_latex(raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not name.lower().endswith(".tex"):
        name = f"{name}.tex"
    # Strip path tricks from filename
    name = name.replace("\\", "/").split("/")[-1][:120]

    db = get_database()
    now = datetime.now(timezone.utc)
    await db.users.update_one(
        {"_id": user["_id"]},
        {
            "$set": {
                "cv_latex_template": tex,
                "cv_latex_template_name": name,
                "cv_latex_template_updated_at": now,
            }
        },
    )
    return {"ok": True, "name": name}


@router.delete("/cv-latex-template")
async def delete_cv_latex_template(user=Depends(get_current_user)):
    db = get_database()
    await db.users.update_one(
        {"_id": user["_id"]},
        {
            "$unset": {
                "cv_latex_template": "",
                "cv_latex_template_name": "",
                "cv_latex_template_updated_at": "",
            }
        },
    )
    return {"ok": True}


def _clean_text(s: str | None, n: int, *, allow_newlines: bool = False) -> str:
    """Strip control chars / injection noise from free text, cap length."""
    allowed = "\n\t" if allow_newlines else " "
    return "".join(ch for ch in (s or "").strip() if ch in allowed or ord(ch) >= 32)[:n]


async def _patch_cv_structured(user: dict, mutate) -> dict:
    """Fetch this user's fresh cv.structured, apply `mutate(structured)` in
    place, persist, and return the mutated dict. `mutate` may raise
    HTTPException (e.g. a dedupe conflict) before anything is written."""
    db = get_database()
    fresh = await db.users.find_one({"_id": user["_id"]})
    cv = (fresh or {}).get("cv") or {}
    structured = dict(cv.get("structured") or {})
    mutate(structured)
    await db.users.update_one(
        {"_id": user["_id"]},
        {"$set": {"cv.structured": structured}},
    )
    return structured


class MasterCvProjectPatch(BaseModel):
    name: str
    description: str = ""
    technologies: list[str] = []


@router.post("/cv/projects")
async def add_master_cv_project(
    payload: MasterCvProjectPatch,
    request: Request,
    user=Depends(get_current_user),
):
    """Append a confirmed project to MASTER CV structured data (chat Accept)."""
    enforce_rate_limit(request, "cv_upload")
    name = _clean_text(payload.name, 200)
    description = _clean_text(payload.description, 2000, allow_newlines=True)
    if not name:
        raise HTTPException(status_code=400, detail="Project name is required.")
    techs = [
        _clean_text(t, 60) for t in (payload.technologies or [])[:20] if str(t).strip()
    ]

    def mutate(structured: dict) -> None:
        projects = list(structured.get("projects") or [])
        if any((p.get("name") or "").strip().lower() == name.lower() for p in projects):
            raise HTTPException(
                status_code=400, detail="That project is already on your MASTER CV."
            )
        projects.append(
            {
                "name": name,
                "description": description,
                "tech": techs,  # the name every reader of the CV uses
                "added_via": "chat_confirm",
            }
        )
        structured["projects"] = projects

    structured = await _patch_cv_structured(user, mutate)
    return {"ok": True, "projects_count": len(structured["projects"])}


class MasterCvExperiencePatch(BaseModel):
    title: str
    company: str = ""
    start: str = ""
    end: str = ""
    bullets: list[str] = []


@router.post("/cv/experience")
async def add_master_cv_experience(
    payload: MasterCvExperiencePatch,
    request: Request,
    user=Depends(get_current_user),
):
    """Append a confirmed role to MASTER CV structured data (chat Accept)."""
    enforce_rate_limit(request, "cv_upload")
    title = _clean_text(payload.title, 200)
    company = _clean_text(payload.company, 200)
    start = _clean_text(payload.start, 40)
    end = _clean_text(payload.end, 40)
    if not title:
        raise HTTPException(status_code=400, detail="Role title is required.")
    bullets = [
        _clean_text(b, 300) for b in (payload.bullets or [])[:20] if str(b).strip()
    ]

    def mutate(structured: dict) -> None:
        experience = list(structured.get("experience") or [])
        if any(
            (e.get("title") or "").strip().lower() == title.lower()
            and (e.get("company") or "").strip().lower() == company.lower()
            for e in experience
        ):
            raise HTTPException(
                status_code=400, detail="That role is already on your MASTER CV."
            )
        experience.append(
            {
                "title": title,
                "company": company,
                "start": start,
                "end": end,
                "bullets": bullets,
                "added_via": "chat_confirm",
            }
        )
        structured["experience"] = experience

    structured = await _patch_cv_structured(user, mutate)
    return {"ok": True, "experience_count": len(structured["experience"])}


class MasterCvSkillPatch(BaseModel):
    category: str = "Other"
    items: list[str] = []


@router.post("/cv/skills")
async def add_master_cv_skills(
    payload: MasterCvSkillPatch,
    request: Request,
    user=Depends(get_current_user),
):
    """Merge confirmed skills into MASTER CV structured data (chat Accept)."""
    enforce_rate_limit(request, "cv_upload")
    category = _clean_text(payload.category or "Other", 60) or "Other"
    items = [_clean_text(s, 60) for s in (payload.items or [])[:20] if str(s).strip()]
    if not items:
        raise HTTPException(status_code=400, detail="At least one skill is required.")

    def mutate(structured: dict) -> None:
        skills = list(structured.get("skills") or [])
        group = next(
            (
                g
                for g in skills
                if isinstance(g, dict)
                and (g.get("category") or "").strip().lower() == category.lower()
            ),
            None,
        )
        if group is None:
            skills.append({"category": category, "items": items})
        else:
            existing = {i.strip().lower() for i in (group.get("items") or [])}
            group["items"] = list(group.get("items") or []) + [
                i for i in items if i.strip().lower() not in existing
            ]
        structured["skills"] = skills

    structured = await _patch_cv_structured(user, mutate)
    return {"ok": True, "skills_count": len(flatten_skills(structured["skills"]))}


class ModelRequest(BaseModel):
    requested_model: str = Field(..., max_length=100)
    note: str = Field("", max_length=500)
    purpose: Literal["rating", "apply_pack", "cv_parsing"] = "rating"


class PromoCode(BaseModel):
    code: str = Field(..., min_length=1, max_length=40)


@router.post("/promo-code")
async def use_promo_code(
    payload: PromoCode, request: Request, user=Depends(get_current_user)
):
    from services import promos

    enforce_rate_limit(request, "promo_code", ident=str(user["_id"]))
    try:
        promo = await promos.redeem(user, payload.code)
    except promos.PromoError as e:
        raise HTTPException(status_code=e.status, detail=str(e))
    n = promo["amount"]
    what = (
        f"{n} free tailored CV{'' if n == 1 else 's'}"
        if promo["kind"] == "pack"
        else f"{n:,} extra credits"
    )
    return {"message": f"You got {what}.", "ends_at": promo["ends_at"]}


@router.post("/rating-model-request")
async def request_model(
    payload: ModelRequest, request: Request, user=Depends(get_current_user)
):
    """User asks for a model outside the self-service catalog, for either
    purpose. Admin sees it as a badge in the admin panel and grants it via
    the matching override route, this just records the ask and best-effort
    pings the admin."""
    enforce_rate_limit(request, "model_request", ident=str(user["_id"]))  # sends mail
    requested_model = payload.requested_model.strip()
    if not requested_model:
        raise HTTPException(status_code=400, detail="requested_model is required.")

    field = PURPOSE_USER_FIELDS[payload.purpose][2]
    db = get_database()
    now = datetime.now(timezone.utc)
    await db.users.update_one(
        {"_id": ObjectId(user["_id"])},
        {
            "$set": {
                field: {
                    "model": requested_model,
                    "note": payload.note.strip(),
                    "requested_at": now,
                }
            }
        },
    )

    if settings.admin_email and smtp_configured():
        try:
            await asyncio.to_thread(
                send_model_request_admin_email,
                to_email=settings.admin_email,
                user_email=user.get("email", ""),
                requested_model=requested_model,
                note=payload.note.strip(),
                purpose=payload.purpose,
            )
        except Exception as e:
            print(
                f"[users] Failed to email admin about model request: {type(e).__name__}"
            )

    return {"message": "Request sent.", "requested_model": requested_model}


# ── Notifications ─────────────────────────────────────────────────────────────
# Small bell/badge, not a full history, computed live from signals that
# already exist (apply-soon/stale-followup job counts, admin model catalog
# entries) rather than a separate stored notification log.


# A job's rated_at/status_at timestamp is set once and never moves again, so comparing
# it against notifications_last_seen_at alone means a still-true condition (an unapplied
# 8+ job, a stale follow-up) can only ever light the badge ONCE, opening the bell one
# time permanently kills it even though nothing was actually resolved. This re-arms the
# badge for still-true, still-actionable conditions after a few days of silence, "new
# model" alerts are a one-time event and deliberately excluded, they have nothing to re-nag about.
NOTIFICATIONS_REMIND_AFTER_DAYS = 3


@router.get("/notifications")
async def get_notifications(user=Depends(get_current_user)):
    db = get_database()
    user_id = str(user["_id"])
    last_seen = user.get("notifications_last_seen_at")
    if isinstance(last_seen, datetime) and last_seen.tzinfo is None:
        last_seen = last_seen.replace(tzinfo=timezone.utc)
    remind_stale = last_seen is not None and (
        datetime.now(timezone.utc) - last_seen
        > timedelta(days=NOTIFICATIONS_REMIND_AFTER_DAYS)
    )

    notifications = []
    unseen_count = 0
    dismissed: dict = {
        k: (v.replace(tzinfo=timezone.utc) if v.tzinfo is None else v)
        for k, v in user.get("dismissed_notifications", {}).items()
    }

    # The dropdown always lists every currently-live item (still actionable,
    # e.g. "3 top matches ready to apply to" stays useful even if you've
    # already seen it). The badge counts what's new since last_seen, OR,
    # if it's been a few days of silence, still-unresolved items too.
    # A dismissed item stays hidden unless it's genuinely re-armed (a new
    # qualifying job/model since the dismiss), see notifications/dismiss.
    apply_soon_dismissed_at = dismissed.get("apply_soon")
    apply_soon_count = await get_apply_soon_count(db, user_id)
    apply_soon_new_since_dismiss = (
        await get_apply_soon_count(db, user_id, since=apply_soon_dismissed_at)
        if apply_soon_dismissed_at
        else apply_soon_count
    )
    if apply_soon_count > 0 and (
        not apply_soon_dismissed_at or apply_soon_new_since_dismiss > 0
    ):
        notifications.append(
            {
                "kind": "apply_soon",
                "key": "apply_soon",
                "message": (
                    f"{apply_soon_count} top match"
                    f"{'es' if apply_soon_count != 1 else ''} scoring 8+/10 ready to apply to"
                ),
                "link": "/",
            }
        )
        apply_soon_new = (
            await get_apply_soon_count(db, user_id, since=last_seen)
            if last_seen
            else apply_soon_count
        )
        if apply_soon_new > 0 or remind_stale:
            unseen_count += 1

    # Named per-job entries, not a bare count, "1 job needs a follow-up" gives
    # nothing to act on. Capped at 5 so a long-neglected pipeline doesn't flood
    # the dropdown; the rest still show up once these are cleared in Kanban.
    # A job dropping out of this query on its own (status change moves
    # status_at forward) is what re-arms a dismissed entry, so dismiss here
    # can suppress unconditionally: no dismissed job stays in this list
    # unless it went stale again.
    stale_jobs = await get_stale_followup_jobs(
        db, user_id, limit=5, last_seen=last_seen, prefs=age_prefs(user)
    )
    for job in stale_jobs:
        key = f"stale_followup:{job['id']}"
        if key in dismissed:
            continue
        status_label = job["status"].replace("_", " ").title()
        notifications.append(
            {
                "kind": "stale_followup",
                "key": key,
                "message": (
                    f"{job['title']}"
                    + (f" at {job['company']}" if job["company"] else "")
                    + f", {status_label} {job['days_stale']}d ago with no update. "
                    "Probably a silent rejection, or worth a follow-up."
                ),
                "link": "/kanban",
            }
        )
        if job["newly_stale"] or remind_stale:
            unseen_count += 1

    # Only compare against a baseline once one exists, otherwise every model
    # ever added would show up as "new" on a user's very first bell check.
    if last_seen:
        purpose_labels = {
            "rating": "job rating",
            "job_chat": "job chat",
            "apply_pack": "apply pack / tailored CV",
            "cv_parsing": "CV parsing",
        }
        for purpose in PURPOSES:
            if purpose == "job_chat":
                continue  # no user picker, so nothing to announce
            key = f"new_model:{purpose}"
            model_dismissed_at = dismissed.get(key)
            new_model_count = await db.rating_models.count_documents(
                {"purpose": purpose, "active": True, "created_at": {"$gt": last_seen}}
            )
            if new_model_count > 0 and model_dismissed_at:
                new_since_dismiss = await db.rating_models.count_documents(
                    {
                        "purpose": purpose,
                        "active": True,
                        "created_at": {"$gt": model_dismissed_at},
                    }
                )
                if new_since_dismiss == 0:
                    continue
            if new_model_count > 0:
                label = purpose_labels[purpose]
                notifications.append(
                    {
                        "kind": "new_model",
                        "key": key,
                        "message": (
                            f"{new_model_count} new AI model"
                            f"{'s' if new_model_count != 1 else ''} available for {label}"
                        ),
                        "link": "/settings",
                    }
                )
                unseen_count += 1

    return {"notifications": notifications, "unseen_count": unseen_count}


@router.post("/notifications/dismiss")
async def dismiss_notification(payload: dict, user=Depends(get_current_user)):
    # One key, or a list of keys ("Clear all"): a single write, so none of them is lost.
    keys = (
        payload.get("keys")
        if isinstance(payload.get("keys"), list)
        else [payload.get("key")]
    )
    keys = [k for k in keys if isinstance(k, str) and 0 < len(k) <= 120][:50]
    if not keys:
        raise HTTPException(status_code=400, detail="key is required")
    db = get_database()
    now = datetime.now(timezone.utc)
    dismissed: dict = {
        k: (v.replace(tzinfo=timezone.utc) if v.tzinfo is None else v)
        for k, v in user.get("dismissed_notifications", {}).items()
    }
    # Self-pruning: no separate cleanup job needed for this volume.
    dismissed = {k: v for k, v in dismissed.items() if (now - v) < timedelta(days=30)}
    for key in keys:
        dismissed[key] = now
    await db.users.update_one(
        {"_id": ObjectId(user["_id"])},
        {"$set": {"dismissed_notifications": dismissed}},
    )
    return {"message": "Dismissed."}


@router.post("/notifications/seen")
async def mark_notifications_seen(user=Depends(get_current_user)):
    db = get_database()
    await db.users.update_one(
        {"_id": ObjectId(user["_id"])},
        {"$set": {"notifications_last_seen_at": datetime.now(timezone.utc)}},
    )
    return {"message": "Marked as seen."}


# ── Skill overrides ───────────────────────────────────────────────────────────


@router.post("/skill-overrides")
async def add_skill_override(payload: SkillOverride, user=Depends(get_current_user)):
    db = get_database()
    skill_key = payload.skill.lower().strip()
    for name, value, limit in (
        ("Skill", skill_key, 60),
        ("Experience", payload.context, 500),
    ):
        if len(value) > limit:
            raise HTTPException(
                status_code=422,
                detail=f"{name} is {len(value)} characters. The limit is {limit}.",
            )

    # Whole-dict write, not a dotted path: "node.js" must stay one key, not
    # nest as {"node": {"js": ...}}. ponytail: read-modify-write, a user
    # editing their own overrides in two tabs at once can lose one edit.
    overrides = dict(user.get("skill_overrides") or {})
    overrides[skill_key] = payload.context
    await db.users.update_one(
        {"_id": ObjectId(user["_id"])}, {"$set": {"skill_overrides": overrides}}
    )
    return {
        "message": f"Override saved for '{skill_key}'.",
        "skill": skill_key,
        "context": payload.context,
    }


@router.get("/skill-overrides")
async def get_skill_overrides(user=Depends(get_current_user)):
    overrides = user.get("skill_overrides", {})
    return {"overrides": [{"skill": k, "context": v} for k, v in overrides.items()]}


@router.delete("/skill-overrides/{skill}")
async def delete_skill_override(skill: str, user=Depends(get_current_user)):
    db = get_database()
    skill_key = skill.lower().strip()

    overrides = dict(user.get("skill_overrides") or {})
    overrides.pop(skill_key, None)
    await db.users.update_one(
        {"_id": ObjectId(user["_id"])}, {"$set": {"skill_overrides": overrides}}
    )
    return {"message": f"Override removed for '{skill_key}'."}


# ── Data transparency & deletion ─────────────────────────────────────────────


@router.get("/data-summary")
async def get_data_summary(user=Depends(get_current_user)):
    """Tell the user exactly what the app stores about them."""
    db = get_database()
    user_id = str(user["_id"])
    cv = user.get("cv")
    overrides = user.get("skill_overrides", {})

    jobs_total = await db.jobs.count_documents({"crawled_by": user_id})
    jobs_rated = await db.jobs.count_documents(
        {"crawled_by": user_id, f"ratings.{user_id}": {"$exists": True}}
    )
    jobs_manual = await db.jobs.count_documents(
        {"crawled_by": user_id, "source": "manual"}
    )
    # What the Jobs page counts: not hidden by hand, and not above the user's level.
    jobs_listed = await db.jobs.count_documents(
        {
            "crawled_by": user_id,
            f"hidden_{user_id}": {"$ne": True},
            "$and": [not_level_hidden(user)],
        }
    )

    usage = await get_user_usage(user_id)

    cv_summary = None
    if cv:
        structured = cv.get("structured", {})
        cv_summary = {
            "filename": cv.get("filename"),
            "uploaded_at": cv.get("uploaded_at"),
            "skills_count": len(flatten_skills(structured.get("skills", []))),
            "experience_count": len(structured.get("experience", [])),
            "projects_count": len(structured.get("projects", [])),
            "education_count": len(structured.get("education", [])),
            "has_raw_text": bool(cv.get("raw_text")),
        }

    return {
        "roast": "Here is what we store about you.",
        "legal_note": (
            f"{settings.app_name} is a job-search tool. Job listings come from "
            "third-party sources, each with its own terms. Your CV and preferences "
            "may be sent to an AI provider to score jobs and write your CV. Read our "
            "Privacy Policy and Terms, linked below. You can download or "
            "delete your data below at any time."
        ),
        "account": {
            "name": user.get("name"),
            "email": user.get("email"),
            "created_at": user.get("created_at"),
        },
        "cv": cv_summary,
        "preferences": {
            "has_preferences": bool(user.get("primary_role")),
            "locations_count": len(markets_of(user)),
            "skills_count": len(user.get("key_skills", [])),
            "about_me_chars": len(user.get("about_me", "") or ""),
            "has_work_authorization": bool(user.get("work_authorization")),
        },
        "skill_overrides_count": len(overrides),
        "jobs": {
            "total": jobs_total,
            "rated": jobs_rated,
            "manual": jobs_manual,
            "listed": jobs_listed,
            "hidden": jobs_total - jobs_listed,
        },
        "usage": {
            "searches_used": usage.get("searches_used", 0),
            "ratings_used": usage.get("ratings_used", 0),
        },
        "third_party_services": [
            "JSearch, job listings",
            *(["Jooble, job listings"] if settings.jooble_enabled else []),
            "Company career boards (Greenhouse, Lever, Ashby), job listings",
            "AI/LLM provider, CV + job description matching",
            "MongoDB, data storage",
        ],
        "stored_items": [
            {
                "key": "account",
                "label": "Account (name, email, password hash)",
                "stored": True,
            },
            {
                "key": "cv",
                "label": "CV, parsed PDF text & structured profile",
                "stored": bool(cv),
            },
            {
                "key": "preferences",
                "label": "Job preferences (roles, locations, salary, about you)",
                "stored": bool(user.get("primary_role") or markets_of(user)),
            },
            {
                "key": "skill_overrides",
                "label": "Skill overrides (your custom skill notes)",
                "stored": len(overrides) > 0,
            },
            {
                "key": "jobs",
                "label": "Saved job listings, ratings, Kanban status",
                "stored": jobs_total > 0,
            },
            {
                "key": "usage",
                "label": "Search & rating usage counters",
                "stored": True,
            },
        ],
    }


# Secrets and working fields. Everything else on the record is the user's to download.
_NOT_EXPORTED = {
    "password_hash", "mfa", "mfa_pending", "cv_embedding", "credit_holds", "tasks",
    "admin_notes",  # written by the admin, for the admin
}  # fmt: skip
_EXPORTED_BY_USER = (
    "support_messages", "search_requests", "ai_usage_log", "ai_events",
    "customer_payments",
)  # fmt: skip


@router.get("/data-export")
async def export_my_data(user=Depends(get_current_user)):
    """Download everything the app stores for this user (GDPR-style portability)."""
    db = get_database()
    user_id = str(user["_id"])

    exported_jobs = []
    async for doc in db.jobs.find(jobs_holding(user_id)):
        job, _, _ = split_job(doc, user_id)  # a shared record: only this user's part
        job.pop("jd_embedding", None)
        job.pop("jd_chunks", None)
        rating = job.get("ratings", {}).get(user_id, {})
        thread = (job.get("job_threads") or {}).get(user_id) or []
        exported_jobs.append(
            {
                **job,
                "id": str(job.pop("_id")) if "_id" in job else "",
                "status": job.get(f"status_{user_id}", "NEW"),
                "hidden": bool(job.get(f"hidden_{user_id}")),
                "score": rating.get("score"),
                "verdict": rating.get("verdict"),
                "matched_strengths": rating.get("matched_strengths", []),
                "gaps": rating.get("gaps", []),
                "chat_thread": thread,
            }
        )
    for job in exported_jobs:
        job.pop("_id", None)

    rows = {}
    for name in _EXPORTED_BY_USER:
        hidden = {"_id": 0, "recorded_by": 0}  # recorded_by is an admin's address
        rows[name] = await db[name].find({"user_id": user_id}, hidden).to_list(None)

    cv = user.get("cv")
    cv_export = None
    if cv:
        cv_export = {
            "filename": cv.get("filename"),
            "uploaded_at": cv.get("uploaded_at"),
            "structured": cv.get("structured"),
            "raw_text_included": True,
            "raw_text": cv.get("raw_text", ""),
        }

    export = {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "account": {
            "name": user.get("name"),
            "email": user.get("email"),
            "created_at": user.get("created_at"),
        },
        "cv": cv_export,
        "preferences": {
            "markets": markets_of(user),
            "switching_from": user.get("switching_from", ""),
            "switching_to": user.get("switching_to", ""),
            "links": links_of(user),
            "primary_role": user.get("primary_role"),
            "secondary_roles": user.get("secondary_roles", []),
            "min_salary": user.get("min_salary", 0),
            "key_skills": user.get("key_skills", []),
            "experience_level": user.get("experience_level"),
            "work_authorization": user.get("work_authorization", ""),
            "avoid_industries": user.get("avoid_industries", []),
            "work_mode": user.get("work_mode", {}),
            "about_me": user.get("about_me", ""),
            "about_me_from_cv": user.get("about_me_from_cv", ""),
            "showcase_projects": user.get("showcase_projects", []),
        },
        "skill_overrides": user.get("skill_overrides", {}),
        "jobs": exported_jobs,
        "record": {k: v for k, v in user.items() if k not in _NOT_EXPORTED},
        "payments": rows.pop("customer_payments"),
        "ai_usage": rows.pop("ai_usage_log"),
        **rows,
    }
    return jsonable_encoder(export, custom_encoder={ObjectId: str})


@router.post("/data-reset")
async def reset_my_data(
    payload: DataResetRequest, request: Request, user=Depends(get_current_user)
):
    """Delete the CV, jobs, ratings, chats, packs and settings. See services/data_reset."""
    user_id = str(user["_id"])
    enforce_rate_limit(request, "data_reset", user_id)
    if not user.get("password_hash"):
        raise HTTPException(
            status_code=400,
            detail="Your account has no password yet. Use 'Forgot password' on the "
            "sign-in page to set one, then reset.",
        )
    if payload.confirm != "RESET":
        raise HTTPException(status_code=400, detail="Type RESET to confirm.")
    if not verify_password(payload.password, user["password_hash"]):
        raise HTTPException(status_code=400, detail="Incorrect password.")
    if may_reset_at(user):
        raise HTTPException(
            status_code=429,
            detail="You can reset once every 24 hours. Try again later.",
        )
    db = get_database()
    busy = HTTPException(
        status_code=409,
        detail="A search, rating or pack is running. Wait for it to finish, then reset.",
    )
    # Marked first, then look: from here on nothing new can start.
    if not await claim_task(user_id, "reset", STALE_SECONDS):
        raise busy
    try:
        user = await db.users.find_one({"_id": user["_id"]})
        if await something_running(db, user):
            raise busy
        return {"jobs_deleted": await reset_user_data(db, user)}
    finally:
        await release_task(user_id, "reset")


@router.delete("/account", status_code=status.HTTP_204_NO_CONTENT)
async def delete_account(payload: DeleteAccountRequest, user=Depends(get_current_user)):
    """Permanently delete the user account and all associated data."""
    if is_admin_user(user):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The admin account cannot be deleted here.",
        )
    if not verify_password(payload.password, user["password_hash"]):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Incorrect password.",
        )

    db = get_database()
    user_id = str(user["_id"])

    gone = await erase_user_data(db, user_id)
    if gone["user"] == 0:
        raise HTTPException(status_code=404, detail="User not found.")

    print(f"[privacy] Deleted account {user_id}: {gone}")
