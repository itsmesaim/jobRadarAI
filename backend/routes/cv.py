"""
CV routes.

POST /cv/upload  , upload CV (PDF, DOCX, ODT, TXT, TeX), parse it, store in MongoDB
GET  /cv/me      , return current user's parsed CV
DELETE /cv/me    , remove CV (so user can re-upload)
"""

from datetime import datetime, timezone

from bson import ObjectId
from services import ai_events
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status

from database import get_database
from deps import get_current_user
from services.settings_limits import settings_problem
from services.countries import canonical_country
from services.markets import MAX_MARKETS, Market, markets_of, split_location
from services.cv_parser import (
    flatten_skills,
    missing_parts,
    process_cv,
    search_skills_from_cv,
)
from services.erasure import erase_cv
from services.limits import (
    credit_hold,
    check_and_increment_cv_upload,
    claim_task,
    refund_cv_upload,
    release_task,
)

router = APIRouter(prefix="/cv", tags=["cv"])

MAX_CV_SIZE = 5 * 1024 * 1024  # 5MB
ALLOWED_EXTENSIONS = {"pdf", "docx", "odt", "txt", "tex"}
CV_UPLOAD_STALE_SECONDS = 180  # a crashed read frees the lock after this
NOT_A_CV = (
    "We found no roles, no skills and no projects in this file, so your current CV "
    "was not changed. This did not use an upload. Upload your CV as a PDF or Word file."
)
MISREAD = (
    "We found no jobs, education or projects in this file, so your current CV was not changed. This did not "
    "use an upload. Please try again in a minute."
)


@router.post("/upload", status_code=status.HTTP_201_CREATED)
async def upload_cv(
    file: UploadFile = File(...),
    user=Depends(get_current_user),
):
    # ── basic validation ──────────────────────────────────
    # Extension, not content-type, browsers send inconsistent/empty MIME
    # types for .odt/.tex, so the filename suffix is the reliable signal.
    extension = (
        (file.filename or "").rsplit(".", 1)[-1].lower() if file.filename else ""
    )
    if extension not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Only PDF, Word (.docx), OpenDocument (.odt), .txt, or .tex files are accepted.",
        )

    file_bytes = await file.read()

    if len(file_bytes) > MAX_CV_SIZE:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="File must be under 5MB.",
        )

    # One CV read per user at a time (double click, second tab, retry while slow). A second
    # request is refused before it costs anything.
    user_id = str(user["_id"])
    if not await claim_task(user_id, "cv_upload", CV_UPLOAD_STALE_SECONDS):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Your CV is already being read. Wait for it to finish.",
        )
    try:
        # Credits first: a refusal here must not use up an upload.
        async with credit_hold(user, "cv_parse") as hold:
            if not hold.ok:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=hold.message,
                )

            upload_ok, upload_msg = await check_and_increment_cv_upload(user)
            if not upload_ok:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=upload_msg,
                )

            # ── parse ─────────────────────────────────────────────
            try:
                raw_text, structured = await process_cv(
                    file_bytes, extension, user=user
                )
                # Any readable text parses. Never let it replace a real CV.
                if not (
                    structured.get("experience")
                    or structured.get("projects")
                    or flatten_skills(structured.get("skills"))
                ):
                    raise ValueError(NOT_A_CV)
                old = (user.get("cv") or {}).get("structured") or {}
                main = ("experience", "education", "projects")
                if any(map(old.get, main)) and not any(map(structured.get, main)):
                    raise ValueError(MISREAD)
                if missing := missing_parts(structured, old, raw_text):
                    structured["parse_warnings"] = [
                        *structured.get("parse_warnings", []),
                        *missing,
                    ]
            except ValueError as e:
                await refund_cv_upload(str(user["_id"]))
                await ai_events.log_event(
                    "ai_failure",
                    operation="cv_upload",
                    user=user,
                    detail=ai_events.brief(e),
                )
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=str(e),
                )
            except Exception as e:
                await refund_cv_upload(str(user["_id"]))
                await ai_events.log_event(
                    "ai_failure",
                    operation="cv_upload",
                    user=user,
                    detail=ai_events.brief(e),
                )
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="We could not read your CV just now. This did not use an upload. Try again in a minute.",
                )

        # Reading takes a while: what the user saved in Settings meanwhile counts.
        db = get_database()
        now = await db.users.find_one({"_id": ObjectId(user["_id"])}) or user

        # A name or location the user corrected in Settings stays corrected.
        structured.update(now.get("contact_edits") or {})

        # ── store in MongoDB ──────────────────────────────────
        update: dict = {
            "$set": {
                "cv": {
                    "raw_text": raw_text,
                    "structured": structured,
                    "uploaded_at": datetime.now(timezone.utc),
                    "filename": file.filename,
                }
            },
            "$unset": {"cv_embedding": ""},
        }

        # Fill empty search prefs from the CV. Never clobber locations or role
        # the user already set. Key skills refresh from this parse.
        autofilled = _autofill_preferences_from_cv(structured, now)
        if now.get("key_skills") != user.get("key_skills"):
            autofilled.pop("key_skills", None)  # edited during the read
        if autofilled:
            update["$set"].update(autofilled)

        await db.users.update_one({"_id": ObjectId(user["_id"])}, update)

        return {
            "message": "CV uploaded and parsed successfully.",
            "structured": structured,
            "autofilled_fields": list(autofilled.keys()),
        }
    finally:
        await release_task(user_id, "cv_upload")


def _autofill_preferences_from_cv(structured: dict, user: dict | None = None) -> dict:
    """Maps parsed CV fields onto Settings.

    Role and search locations fill only when empty so a re-upload does not
    wipe Job search. Key skills always refresh from this CV (short search
    list). about_me is never touched. about_me_from_cv follows the new CV.
    """
    fields: dict = {}
    user = user or {}

    experience = structured.get("experience") or []
    if (
        experience
        and experience[0].get("title")
        and not str(user.get("primary_role") or "").strip()
        # A title the Settings save would refuse is left out, never cut.
        and not settings_problem({"primary_role": experience[0]["title"]}, {})
    ):
        fields["primary_role"] = experience[0]["title"]

    location = (structured.get("location") or "").strip()
    saved = user.get("markets")
    nothing_chosen = saved == [] or (
        saved is None
        and not any(str(x).strip() for x in user.get("preferred_locations") or [])
    )
    country, city = (
        split_location(location) if location and nothing_chosen else ("", "")
    )
    country = (
        canonical_country(country) or ""
    )  # a CV address that is not a country adds nothing
    if country:
        cards = markets_of(user)  # may hold a switched-off card with the visa answer
        card = next((c for c in cards if c["country"] == country), None)
        if not card:
            card = Market(country=country).model_dump()
            cards.append(card)
        card["active"] = True
        card["cities"] = [city] if city else []
        fields["markets"] = cards[:MAX_MARKETS]

    search = search_skills_from_cv(structured.get("skills") or [])
    if search:
        fields["key_skills"] = search

    summary = (structured.get("summary") or "").strip()
    if summary:
        fields["about_me_from_cv"] = summary[:5000]  # the Settings save cap

    return fields


@router.get("/me")
async def get_my_cv(user=Depends(get_current_user)):
    cv = user.get("cv")
    if not cv:
        # No CV yet is a normal state, not an error: an empty 200 keeps the browser console clean.
        return {"filename": None, "uploaded_at": None, "structured": None}
    # don't return raw_text in list view, it's large
    return {
        "filename": cv.get("filename"),
        "uploaded_at": cv.get("uploaded_at"),
        "structured": cv.get("structured"),
    }


@router.post("/reviewed", status_code=status.HTTP_204_NO_CONTENT)
async def mark_cv_reviewed(user=Depends(get_current_user)):
    """The user checked what did not match their CV text: stop showing the list."""
    await get_database().users.update_one(
        {"_id": user["_id"]}, {"$unset": {"cv.structured.parse_warnings": ""}}
    )


@router.delete("/me", status_code=status.HTTP_204_NO_CONTENT)
async def delete_my_cv(user=Depends(get_current_user)):
    await erase_cv(get_database(), str(user["_id"]))
