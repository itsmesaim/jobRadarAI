"""
Jobs routes.

GET   /jobs             , list all jobs with user's rating
GET   /jobs/{id}/brief  , export job brief
PATCH /jobs/{id}/status , update kanban status
GET   /jobs/{id}        , single job detail
POST  /jobs/rate-all    , trigger rating for all unrated jobs
POST  /jobs/manual      , paste a JD manually and rate it instantly
"""

import asyncio
import json
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import quote
from typing import Literal

from bson import ObjectId
from services.jd_text import (
    MADE_FROM_TEXT,
    is_incomplete_jd,
    is_short_preview,
)
from services import promos
from services.ai_usage import refund_ai_usage, start_ledger
from services import ai_events, review
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field, field_validator

from services.job_filters import level_hidden_query, not_level_hidden, years_asked
from services.job_age import (
    age_bucket,
    age_prefs,
    check_listing,
    effective_dt,
    cleanup_keeps,
    engaged_clause,
    listing_age,
    needs_followup,
    open_job_query,
    parse_closing_date,
    parse_dt,
)
from config import settings
from database import get_database
from deps import get_current_user
from core.rate_limit import enforce_rate_limit
from routes.admin import _require_admin
from services.job_dedup import (
    content_fingerprint,
    find_duplicate_job,
    hash_url,
    same_job,
    text_key,
)
from services.rating import (
    RATING_IN_PROGRESS,
    generate_job_brief,
    is_billable_rating,
    keeps_old_rating,
    log_rating_drift,
    rate_all_jobs_for_user,
    rateable_jobs,
    unrated_jobs_filter,
    rate_job_for_user,
    is_insufficient,
    stamp_rating,
    stance_of_comment,
)
from services.apply_pack import (
    ApplyPackContent,
    MIN_APPLY_PACK_SCORE,
    NO_SCORE_CONFIRM,
    format_apply_pack,
    generate_apply_pack_stream,
)
from services.calibration import regenerate_calibration_notes
from services.cv_latex_boilerplate import (
    compile_apply_pack_cover_letter_pdf,
    compile_apply_pack_cv_pdf,
    suggested_pdf_filename,
)
from services.pdf_compile import PdfBusyError, PdfCompileError, compile_once, pdf_key
from services.countries import canonical_country
from services.jd_extract import extract_fields, llm_title_company
from services.places import search_pattern
from services.language import looks_english
from services.limits import (
    check_ai_token_quota,
    check_and_increment_apply_pack,
    credit_hold,
    release_credits,
    reserve_credits,
    claim_task,
    release_task,
    check_and_increment_rating,
    get_remaining_apply_packs,
    get_remaining_ratings,
    get_user_usage,
    rating_limit_message,
    refund_apply_pack,
    refund_rating,
    task_running,
    RESET_STALE_SECONDS,
)
from services.text_cleanup import clean_candidate_text
from services.url_fetch import fetch_job_page_text

router = APIRouter(prefix="/jobs", tags=["jobs"])

# Shared generation task per user+job so a client disconnect or double-click
# does not cancel the LLM work or 429 the retry. In-memory is same-process
# only; Mongo apply_pack_generating survives refresh and other workers.
_apply_pack_tasks: dict[str, asyncio.Task] = {}


async def stop_apply_packs() -> None:
    """The server is stopping: end every running build and wait until each has given back
    what it took. Must run while the database is still open. Safe to call twice."""
    tasks = [t for t in _apply_pack_tasks.values() if not t.done()]
    for task in tasks:
        if not task.cancelling():  # a second cancel would interrupt the refund
            task.cancel()
    if tasks:
        await asyncio.wait(tasks, timeout=10)


# Builds a user has started and not finished. Reserved with no await between the check and
# the increment, so simultaneous clicks cannot all pass the per-user cap.
_user_pack_slots: dict[str, int] = {}

# Each generation is up to 3 LLM calls (draft/critique/revision, 300s each);
# unthrottled concurrent generations from one user (e.g. many open job tabs)
# can pile up real load, so cap how many a single user can have running.
MAX_CONCURRENT_APPLY_PACKS_PER_USER = 2
_PACK_GEN_STALE = timedelta(minutes=12)


def _as_utc(value) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _pack_is_generating(job: dict, user_id: str) -> bool:
    started = _as_utc((job.get("apply_pack_generating") or {}).get(user_id))
    if not started:
        return False
    return datetime.now(timezone.utc) - started < _PACK_GEN_STALE


async def _claim_apply_pack_generation(db, job_id: str, user_id: str) -> bool:
    now = datetime.now(timezone.utc)
    field = f"apply_pack_generating.{user_id}"
    doc = await db.jobs.find_one_and_update(
        {
            "_id": ObjectId(job_id),
            "$or": [
                {field: {"$exists": False}},
                {field: None},
                {field: {"$lt": now - _PACK_GEN_STALE}},
            ],
        },
        {"$set": {field: now}},
    )
    return doc is not None


async def _release_apply_pack_generation(db, job_id: str, user_id: str) -> None:
    await db.jobs.update_one(
        {"_id": ObjectId(job_id)},
        {"$unset": {f"apply_pack_generating.{user_id}": ""}},
    )


async def clear_cut_off_packs(db) -> int:
    """At start-up no build is running: a mark left by a server that stopped would make
    the next build wait for it. ponytail: one server process, as deployed; with more, give
    each mark its process's id."""
    left = await db.jobs.update_many(
        {"apply_pack_generating": {"$exists": True}},
        {"$unset": {"apply_pack_generating": ""}},
    )
    return left.modified_count


async def _wait_for_apply_pack(
    db, job_id: str, user_id: str, rating: dict, cv_uploaded_at, replaces: dict | None
) -> dict | None:
    """The pack another build makes. `replaces`: the pack a rebuild was asked for, which
    is never the answer."""
    deadline = datetime.now(timezone.utc) + _PACK_GEN_STALE
    while datetime.now(timezone.utc) < deadline:
        job = await db.jobs.find_one({"_id": ObjectId(job_id)})
        if not job:
            return None
        cached = (job.get("apply_pack_cache") or {}).get(user_id)
        if _apply_pack_cache_fresh(cached, rating, cv_uploaded_at) and not (
            replaces and cached.get("generated_at") == replaces.get("generated_at")
        ):
            return {
                "pack": cached["pack"],
                "ats": cached["ats"],
                "content": cached.get("content"),
            }
        if not _pack_is_generating(job, user_id):
            return None
        await asyncio.sleep(1.5)
    return None


def _stamp(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.isoformat()
    return str(value)


def _apply_pack_cache_fresh(cached: dict | None, rating: dict, cv_uploaded_at) -> bool:
    """Ready until this job is re-rated or the CV is replaced. No clock expiry."""
    if not cached or "content" not in cached:
        return False
    return _stamp(cached.get("rated_at")) == _stamp(rating.get("rated_at")) and _stamp(
        cached.get("cv_uploaded_at")
    ) == _stamp(cv_uploaded_at)


def _score_outdated(rating: dict, cv_uploaded_at) -> bool:
    """The score was made with a CV the user has replaced since."""
    rated_at, uploaded = _as_utc(rating.get("rated_at")), _as_utc(cv_uploaded_at)
    if not rated_at or not uploaded:
        return False
    used = _as_utc(rating.get("cv_uploaded_at"))  # not on scores saved before 2027
    return used != uploaded if used else rated_at < uploaded


_PARTIAL_ATS_META_KEYS = ("unaudited", "user_questions", "humanizer_fallback")


def _merge_partial_ats(prev_ats: dict | None, new_ats: dict) -> dict:
    """A CV-only/cover-only rebuild doesn't re-run the ATS/humanize graph, so
    `new_ats` always carries the field defaults (unaudited=False, no
    questions, no fallback) rather than what the last full build actually
    found. Keep those 3 quality-meta fields from the prior cached ATS blob;
    `alignment_pct`/`matched`/`missing`/`fixes` still come fresh from `new_ats`."""
    if not prev_ats:
        return new_ats
    merged = dict(new_ats)
    for key in _PARTIAL_ATS_META_KEYS:
        merged[key] = prev_ats.get(key, new_ats.get(key))
    return merged


VALID_STATUSES = [
    "NEW",
    "SAVED",
    "APPLIED",
    "INTERVIEWING",
    "OFFER",
    "REJECTED",
    "FOLLOWUP",
    "HALF_APPLIED",
]

PIPELINE_STATUSES = [s for s in VALID_STATUSES if s != "NEW"]

# Statuses that represent completed/terminal actions, excluded from the default "Active" view
TERMINAL_STATUSES = ["APPLIED", "REJECTED", "OFFER"]


class StatusUpdate(BaseModel):
    status: str
    reason: str | None = None


_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


class ManualJD(BaseModel):
    """Everything here is typed or pasted by the user: cap sizes, strip control
    characters, and only allow http(s) links (a javascript: URL would become a
    clickable Apply link)."""

    title: str = Field(max_length=120)
    company: str = Field(max_length=100)
    url: str = Field(default="", max_length=2000)
    jd_text: str = Field(max_length=40000)
    location: str = Field(default="", max_length=100)
    salary_text: str = Field(default="", max_length=80)
    # Of a linked page: its text as company and title are guessed from it.
    guess_text: str = Field(default="", max_length=60000)

    @field_validator(
        "title",
        "company",
        "location",
        "salary_text",
        "jd_text",
        "guess_text",
        mode="after",
    )
    @classmethod
    def _strip_ctrl(cls, v: str) -> str:
        return _CTRL.sub("", v).strip()

    @field_validator("url", mode="after")
    @classmethod
    def _http_only(cls, v: str) -> str:
        v = v.strip()
        if v and not re.match(r"https?://", v, re.I):
            raise ValueError("Job URL must start with http:// or https://")
        return v


class ParseTextRequest(BaseModel):
    text: str = Field(max_length=60000)


class FetchUrlRequest(BaseModel):
    url: str


def _format_job(
    job: dict, user_id: str, cv_uploaded_at=None, prefs: dict | None = None
) -> dict:
    rating = job.get("ratings", {}).get(user_id, {})
    cached = (job.get("apply_pack_cache") or {}).get(user_id)
    posted = job.get("posted_at") or job.get("crawled_at")
    # While a background rate-all worker has claimed this job it holds a
    # placeholder rating with verdict=RATING_IN_PROGRESS and score=0 so a
    # second overlapping run won't re-rate it. Never leak that internal
    # sentinel to the client, surface it as an explicit flag instead so
    # the UI can show a real "rating in progress" state.
    in_progress = rating.get("verdict") == RATING_IN_PROGRESS
    prefs = prefs or age_prefs(None)
    age_days, age_basis = listing_age(job)
    insufficient = is_insufficient(rating)
    return {
        "id": str(job["_id"]),
        "title": job.get("title"),
        "url": job.get("url"),
        "snippet": job.get("snippet", "")[:300],
        "crawled_at": job.get("crawled_at"),
        "posted_at": posted,
        # True posting date only (None if the source never gave one), lets
        # the UI distinguish "posted 20m ago" from "we just happened to pull
        # it a moment ago" (crawled_at) rather than always faking one from
        # the other.
        "posted_at_actual": job.get("posted_at"),
        "rated_at": rating.get("rated_at"),
        "source": job.get("source", "manual"),
        "company": job.get("company", ""),
        "location": job.get("location", ""),
        "salary_text": job.get("salary_text", ""),
        # More years than the user's level: the card says so, the job stays.
        "years_asked": years_asked(
            {"experience_level": prefs.get("level")}, job.get("full_text", "")
        ),
        "score": None if in_progress or insufficient else rating.get("score", None),
        "insufficient_info": insufficient,
        "score_outdated": not (in_progress or insufficient)
        and rating.get("score") is not None
        and _score_outdated(rating, cv_uploaded_at),
        "short_preview": is_short_preview(job),
        "matched_strengths": [] if in_progress else rating.get("matched_strengths", []),
        "gaps": [] if in_progress else rating.get("gaps", []),
        "verdict": (
            "Not rated yet" if in_progress else rating.get("verdict", "Not rated yet")
        ),
        "auto_reject": rating.get("auto_reject", False),
        "work_rights_note": rating.get("work_rights_note", ""),
        "status": job.get(f"status_{user_id}", "NEW"),
        # When the status last changed: "Applied 9 days ago" and follow-up nudges.
        "status_at": job.get(f"status_at_{user_id}"),
        # Age from the posted date, else the date we added it (age_basis says which).
        "age_days": age_days,
        "age_basis": age_basis,
        "age_bucket": age_bucket(job, user_id, prefs=prefs),
        "needs_followup": needs_followup(job, user_id, prefs=prefs),
        "rating_in_progress": in_progress,
        "rated_by_model": None if in_progress else rating.get("rated_by_model"),
        "apply_pack_in_progress": (
            f"{user_id}:{job.get('_id')}" in _apply_pack_tasks
            or _pack_is_generating(job, user_id)
        ),
        "apply_pack_ready": _apply_pack_cache_fresh(cached, rating, cv_uploaded_at),
        # Closing date (parsed at crawl) and this user's liveness-check result,
        # for the JobCard "Closes in 3d" / "Closed" badge.
        "closes_at": (
            None if job.get(f"reopened_{user_id}_at") else job.get("closes_at")
        ),
        "listing_closed": bool(job.get(f"closed_{user_id}_at")),
    }


def _user_job_filter(user_id: str) -> dict:
    """Mongo filter: only jobs owned by this user (never shared/orphan rows)."""
    return {"crawled_by": user_id}


def _build_list_query(
    user_id: str,
    *,
    score_min: int,
    score_max: int,
    rating: str,
    status: str | None,
    source: str | None,
    q: str | None,
    exclude_terminal: bool = False,
) -> dict:
    """Mongo query for per-user job list (score/status/source/text in DB)."""
    hidden_key = f"hidden_{user_id}"
    status_key = f"status_{user_id}"
    rating_key = f"ratings.{user_id}.score"

    query: dict = {**_user_job_filter(user_id), hidden_key: {"$ne": True}}
    searching = bool(q and q.strip())

    if status == "NEW":
        # Jobs never touched in Kanban have no status field at all yet, they're
        # implicitly NEW (see the formatter default at line ~112 and the same
        # convention in _list_kanban_jobs' new_jobs query below).
        query["$or"] = [{status_key: {"$exists": False}}, {status_key: "NEW"}]
    elif status:
        query[status_key] = status
    elif exclude_terminal and not searching:
        # Don't apply this while searching, a query for a job the user
        # already marked APPLIED/REJECTED should still find it.
        query[status_key] = {"$nin": TERMINAL_STATUSES}

    if source:
        query["source"] = source

    and_clauses: list[dict] = []
    if exclude_terminal and not status and not searching:
        # Active view hides closed listings the user never touched. A job they saved,
        # moved along the pipeline or chatted about stays, with its "Closed" label.
        and_clauses.append({"$or": [engaged_clause(user_id), open_job_query(user_id)]})

    if searching:
        pattern = re.escape(q.strip())
        place = search_pattern(q, canonical_country(q))
        and_clauses.append(
            {
                "$or": [
                    {"title": {"$regex": pattern, "$options": "i"}},
                    {"company": {"$regex": pattern, "$options": "i"}},
                    {"location": {"$regex": place, "$options": "i"}},
                    {"full_text": {"$regex": pattern, "$options": "i"}},
                ]
            }
        )

    # Score/rating filters narrow what you're browsing, they combine with a
    # search term (AND), they don't get overridden by it. A search for "Ireland"
    # with score 6+ set should only surface Ireland jobs scoring 6+.
    if rating == "unrated":
        query[f"ratings.{user_id}"] = {"$exists": False}
    elif rating == "rated":
        query[rating_key] = {"$gte": score_min, "$lte": score_max}
    elif score_min > 0 or score_max < 10:
        and_clauses.append(
            {
                "$or": [
                    {rating_key: {"$gte": score_min, "$lte": score_max}},
                    {f"ratings.{user_id}": {"$exists": False}},
                ]
            }
        )

    if and_clauses:
        query["$and"] = and_clauses

    return query


def _passes_job_filters(
    job: dict,
    formatted: dict,
    *,
    score_min: int,
    score_max: int,
    rating: str,
    status: str | None,
    source: str | None,
    q: str | None,
) -> bool:
    score = formatted.get("score")
    searching = bool(q and q.strip())

    # Score/rating filters narrow what you're browsing, they combine with a
    # search term (AND), not overridden by it (see _build_list_query).
    if rating == "unrated":
        if score is not None or formatted.get("insufficient_info"):
            return False
    elif rating == "rated":
        if score is None or score < score_min or score > score_max:
            return False
    elif score is not None and (score < score_min or score > score_max):
        return False

    if status and formatted.get("status") != status:
        return False
    if source and job.get("source") != source:
        return False
    if searching:
        searchable = " ".join(
            [
                job.get("title", ""),
                job.get("company", ""),
                job.get("location", ""),
                job.get("full_text", ""),
            ]
        ).lower()
        # The place is matched the way the database search does it, in any language.
        place = search_pattern(q, canonical_country(q))
        if q.lower().strip() not in searchable and not re.search(
            place, job.get("location") or "", re.I
        ):
            return False
    return True


def _dedupe_and_format_jobs(
    jobs: list[dict],
    user_id: str,
    *,
    cv_uploaded_at=None,
    score_min: int,
    score_max: int,
    rating: str,
    status: str | None,
    source: str | None,
    q: str | None,
    prefs: dict | None = None,
) -> list[dict]:
    shown: list[tuple[dict, dict]] = []
    for job in jobs:
        formatted = _format_job(job, user_id, cv_uploaded_at, prefs)
        if _passes_job_filters(
            job,
            formatted,
            score_min=score_min,
            score_max=score_max,
            rating=rating,
            status=status,
            source=source,
            q=q,
        ):
            shown.append((job, formatted))

    # Copies of one job: the one the user saved or applied to stays, else the first.
    kept: dict[str, list[dict]] = {}
    copies: set[int] = set()
    for job, _ in sorted(
        shown, key=lambda s: s[0].get(f"status_{user_id}") in (None, "NEW")
    ):
        same_title = kept.setdefault((job.get("title") or "").strip().lower(), [])
        if any(same_job(job, other) for other in same_title):
            copies.add(id(job))
        else:
            same_title.append(job)
    return [formatted for job, formatted in shown if id(job) not in copies]


async def _list_kanban_jobs(
    db,
    user_id: str,
    *,
    cv_uploaded_at=None,
    score_min: int,
    score_max: int,
    rating: str,
    status: str | None,
    source: str | None,
    q: str | None,
    prefs: dict | None = None,
    level_ok: dict | None = None,
) -> list[dict]:
    """Return all visible pipeline jobs plus recent NEW jobs.

    Pipeline jobs are always included so re-searching for new roles does not
    drop cards the user already moved on the board.
    """
    status_key = f"status_{user_id}"
    hidden_key = f"hidden_{user_id}"
    level_ok = level_ok or {}

    base = _user_job_filter(user_id)
    pipeline_jobs = await db.jobs.find(
        {
            **base,
            status_key: {"$in": PIPELINE_STATUSES},
            hidden_key: {"$ne": True},
        }
    ).to_list(length=500)

    new_jobs = (
        await db.jobs.find(
            {
                **base,
                hidden_key: {"$ne": True},
                "$or": [{status_key: {"$exists": False}}, {status_key: "NEW"}],
                "$and": [level_ok],
            }
        )
        .sort("crawled_at", -1)
        .limit(200)
        .to_list(length=200)
    )

    seen_ids: set[str] = set()
    merged: list[dict] = []
    for job in pipeline_jobs + new_jobs:
        job_id = str(job["_id"])
        if job_id in seen_ids:
            continue
        seen_ids.add(job_id)
        merged.append(job)

    return _dedupe_and_format_jobs(
        merged,
        user_id,
        cv_uploaded_at=cv_uploaded_at,
        score_min=score_min,
        score_max=score_max,
        rating=rating,
        status=status,
        source=source,
        q=q,
        prefs=prefs,
    )


# ── LIST ─────────────────────────────────────────────────
LIST_SCAN_CAP = 3000


async def _old_job_counts(db, user: dict, prefs: dict) -> tuple[int, int]:
    """(how many jobs are in Old jobs, how many of them arrived since you last opened it)."""
    user_id = str(user["_id"])
    seen = parse_dt(user.get("old_seen_at"))
    rows = await db.jobs.find(
        {
            **_user_job_filter(user_id),
            f"hidden_{user_id}": {"$ne": True},
            "$nor": engaged_clause(user_id)["$or"],
            "$and": [not_level_hidden(user)],
        },
        {"posted_at": 1, "crawled_at": 1},
    ).to_list(length=LIST_SCAN_CAP)
    old = [j for j in rows if age_bucket(j, user_id, prefs=prefs) == "old"]
    fresh = [
        j for j in old if not seen or (parse_dt(j.get("crawled_at")) or seen) > seen
    ]
    return len(old), len(fresh)


@router.post("/old/seen")
async def mark_old_jobs_seen(user=Depends(get_current_user)):
    """The Old jobs tab was opened: its "N new" badge starts again from now."""
    await get_database().users.update_one(
        {"_id": user["_id"]}, {"$set": {"old_seen_at": datetime.now(timezone.utc)}}
    )
    return {"ok": True}


@router.get("")
async def list_jobs(
    user=Depends(get_current_user),
    score_min: int = 0,
    score_max: int = 10,
    rating: str = "all",
    status: str = None,
    source: str = None,
    q: str = None,
    page: int = 1,
    limit: int = 20,
    kanban: bool = False,
    exclude_terminal: bool = False,
    job_id: str = None,
    sort: Literal["score", "newest"] = "newest",
    age: Literal["active", "old", "all", "filtered"] = "active",
):
    db = get_database()
    user_id = str(user["_id"])
    cv_uploaded_at = (user.get("cv") or {}).get("uploaded_at")
    prefs = {**age_prefs(user), "level": user.get("experience_level")}
    level_hidden = level_hidden_query(user)
    level_ok = not_level_hidden(user)
    listed = {
        **_user_job_filter(user_id),
        f"hidden_{user_id}": {"$ne": True},
        "$and": [level_ok],
    }

    if rating not in ("all", "rated", "unrated"):
        raise HTTPException(
            status_code=400,
            detail="rating must be one of: all, rated, unrated",
        )

    if job_id:
        # Deep-link lookup (e.g. "CVs you've built" dropdown), exact job,
        # ignores every other filter so it can never be hidden by them.
        try:
            job = await db.jobs.find_one(
                {"_id": ObjectId(job_id), **_user_job_filter(user_id)}
            )
        except Exception:
            job = None
        results = [_format_job(job, user_id, cv_uploaded_at, prefs)] if job else []
        return {
            "jobs": results,
            "page": 1,
            "limit": 1,
            "total": len(results),
            "pages": 1,
            "account_total": await db.jobs.count_documents(listed),
        }

    if kanban:
        results = await _list_kanban_jobs(
            db,
            user_id,
            cv_uploaded_at=cv_uploaded_at,
            score_min=score_min,
            score_max=score_max,
            rating=rating,
            status=status,
            source=source,
            q=q,
            prefs=prefs,
            level_ok=level_ok,
        )
        total = len(results)
        return {
            "jobs": results,
            "page": 1,
            "limit": total,
            "total": total,
            "pages": 1,
            "account_total": await db.jobs.count_documents(listed),
        }

    mongo_query = _build_list_query(
        user_id,
        score_min=score_min,
        score_max=score_max,
        rating=rating,
        status=status,
        source=source,
        q=q,
        exclude_terminal=exclude_terminal,
    )
    # "filtered" is the list of what the level hides; every other view leaves it out.
    if age == "filtered":
        only = level_hidden or {"_id": {"$in": []}}
    else:
        only = level_ok
    mongo_query["$and"] = [*mongo_query.get("$and", []), only]
    all_jobs = (
        await db.jobs.find(mongo_query)
        .sort([("posted_at", -1), ("crawled_at", -1)])
        .limit(LIST_SCAN_CAP)
        .allow_disk_use(True)
        .to_list(length=LIST_SCAN_CAP)
    )

    # Freshest first by real date (posted_at may be a str or datetime or missing);
    # a plain Mongo sort puts null-posted_at jobs below 4-week-old ones.
    all_jobs.sort(key=effective_dt, reverse=True)

    filtered = _dedupe_and_format_jobs(
        all_jobs,
        user_id,
        cv_uploaded_at=cv_uploaded_at,
        score_min=score_min,
        score_max=score_max,
        rating=rating,
        status=status,
        source=source,
        q=q,
        prefs=prefs,
    )
    # Old jobs: untouched and past the "old" age. Hidden from the main list, never deleted.
    if age == "active":
        filtered = [j for j in filtered if j["age_bucket"] != "old"]
    elif age == "old":
        filtered = [j for j in filtered if j["age_bucket"] == "old"]

    if sort == "score":
        # Best match first, unscored last; the date order above breaks ties.
        filtered.sort(
            key=lambda j: j.get("score") if j.get("score") is not None else -1,
            reverse=True,
        )

    total = len(filtered)
    skip = (page - 1) * limit
    page_jobs = filtered[skip : skip + limit]
    account_total = await db.jobs.count_documents(listed)
    filtered_total = 0
    if level_hidden:
        filtered_total = await db.jobs.count_documents(
            {**listed, "$and": [level_hidden]}
        )

    old_total, old_new = await _old_job_counts(db, user, prefs)
    return {
        "jobs": page_jobs,
        "page": page,
        "limit": limit,
        "total": total,
        "pages": max(1, (total + limit - 1) // limit) if total else 1,
        "account_total": account_total,
        "old_total": old_total,
        "old_new": old_new,
        "filtered_total": filtered_total,
    }


# "Just built, go look" is the point of this list, not an archive, bound it
# to a rolling window so it can't quietly grow into a permanent CV inventory.
APPLY_PACK_HISTORY_DAYS = 4


@router.get("/apply-packs")
async def list_apply_packs(
    user=Depends(get_current_user), page: int = 1, limit: int = 20
):
    """Jobs with a currently-ready apply pack, built in the last
    APPLY_PACK_HISTORY_DAYS days, most recent first. Mirrors the "CV ready"
    badge (apply_pack_ready), so a job re-rated or CV-updated since it was
    built drops off here too, not just off the card.
    """
    db = get_database()
    user_id = str(user["_id"])
    cv_uploaded_at = (user.get("cv") or {}).get("uploaded_at")
    cache_key = f"apply_pack_cache.{user_id}"
    cutoff = datetime.now(timezone.utc) - timedelta(days=APPLY_PACK_HISTORY_DAYS)

    all_jobs = (
        await db.jobs.find(
            {
                **_user_job_filter(user_id),
                f"{cache_key}.generated_at": {"$gte": cutoff},
            }
        )
        .sort(f"{cache_key}.generated_at", -1)
        .to_list(length=500)
    )
    formatted = []
    for job in all_jobs:
        fmt = _format_job(job, user_id, cv_uploaded_at, age_prefs(user))
        if not fmt["apply_pack_ready"]:
            continue
        fmt["cv_generated_at"] = job["apply_pack_cache"][user_id].get("generated_at")
        formatted.append(fmt)

    start = (page - 1) * limit
    page_items = formatted[start : start + limit]
    return {"jobs": page_items, "page": page, "limit": limit, "total": len(formatted)}


# ── RATE ALL ─────────────────────────────────────────────
RerateScope = Literal["unrated", "saved", "all"]

# Re-rating already-scored jobs (scope != "unrated") re-runs the LLM on jobs
# that normally would never be re-billed. This cooldown gates every account
# except the admin (settings.admin_email), full_access users still wait,
# only the admin can force a re-rate on demand.
RERATE_COOLDOWN_MINUTES = 48 * 60  # once in a 2 days;


def _rerate_queue_filter(user_id: str, scope: RerateScope) -> dict:
    """scope="unrated" (default) is the normal rate-all queue. "saved"
    re-rates jobs the user has tracked in their Kanban pipeline (status !=
    NEW) even if already scored, self-serve, still costs normal rating
    quota. "all" re-rates every job regardless of status/score, admin-only,
    for rolling out a rating-logic fix across a user's full history."""
    if scope == "unrated":
        return unrated_jobs_filter(user_id)
    base = {
        "crawled_by": user_id,
        f"ratings.{user_id}.verdict": {"$ne": RATING_IN_PROGRESS},
    }
    if scope == "saved":
        return {**base, f"status_{user_id}": {"$in": PIPELINE_STATUSES}}
    return base  # scope == "all"


@router.get("/rate-all/quote")
async def rate_all_quote(
    scope: RerateScope = "unrated", user=Depends(get_current_user)
):
    """How many jobs a scoring run would take and what it costs, to ask before starting."""
    from routes.crawler import _score_rest_credits

    queue = await rateable_jobs(
        get_database(),
        user,
        _rerate_queue_filter(str(user["_id"]), scope),
        projection={"posted_at": 1, "crawled_at": 1},
        include_old=scope == "all",
    )
    return {"jobs": len(queue), "credits": await _score_rest_credits(user, len(queue))}


@router.post("/rate-all")
async def rate_all(
    background_tasks: BackgroundTasks,
    scope: RerateScope = "unrated",
    auto: bool = False,
    user=Depends(get_current_user),
):
    """auto=true is the after-search run: only the best settings.auto_score_top_n jobs are scored."""
    if auto and not user.get("auto_score", True):
        return {"message": "Auto-scoring is off.", "queued": 0, "will_rate_up_to": 0}

    if scope == "all":
        # Re-rates the user's ENTIRE job history regardless of status/score,
        # expensive and rewrites existing ratings, so admin-only for now.
        _require_admin(user)

    db = get_database()
    user_id = str(user["_id"])

    is_admin = (user.get("email") or "").strip().lower() == (
        settings.admin_email or ""
    ).strip().lower()
    if scope != "unrated" and not is_admin:
        last_rerate = user.get("last_rerate_at")
        if last_rerate:
            if last_rerate.tzinfo is None:
                last_rerate = last_rerate.replace(tzinfo=timezone.utc)
            elapsed = datetime.now(timezone.utc) - last_rerate
            wait_left = timedelta(minutes=RERATE_COOLDOWN_MINUTES) - elapsed
            if wait_left > timedelta(0):
                wait_hours = int(wait_left.total_seconds() // 3600) + 1
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"Re-rate already run recently, try again in {wait_hours}h.",
                )

    queue_filter = _rerate_queue_filter(user_id, scope)

    # Quick visibility into the current "rating queue" size before accepting
    pending_count = 0
    try:
        pending_count = len(
            await rateable_jobs(
                db,
                user,
                queue_filter,
                projection={"posted_at": 1, "crawled_at": 1},
                include_old=scope == "all",
            )
        )
        print(
            f"[rating] [route] /rate-all(scope={scope}): current pending jobs in queue for user: {pending_count}"
        )
    except Exception:
        pass

    token_ok, token_msg = await check_ai_token_quota(user)
    if not token_ok:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=token_msg,
        )

    remaining = await get_remaining_ratings(user)
    if remaining <= 0:
        usage = await get_user_usage(user_id)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=rating_limit_message(usage.get("rating_limit", 0)),
        )

    if pending_count == 0:
        return {
            "message": (
                "No jobs to re-rate."
                if scope != "unrated"
                else "No unrated jobs to rate."
            ),
            "queued": 0,
            "ratings_remaining": remaining,
        }

    print(
        f"[rating] [route] /rate-all(scope={scope}) accepted for user={user_id}, spawning background task rate_all_jobs_for_user (real work happens async)"
    )
    now = datetime.now(timezone.utc)
    update_fields = {"last_manual_rate_at": now}
    if scope != "unrated":
        update_fields["last_rerate_at"] = now
    await db.users.update_one({"_id": user["_id"]}, {"$set": update_fields})
    top_n = settings.auto_score_top_n if (auto and scope == "unrated") else None
    background_tasks.add_task(
        rate_all_jobs_for_user,
        user,
        queue_filter=queue_filter,
        top_n=top_n,
        include_old=scope == "all",  # "all" means every job, old untouched ones too
    )
    will_try = min(pending_count, top_n) if top_n else pending_count
    return {
        "message": (
            "Re-rating started in background."
            if scope != "unrated"
            else "Rating started in background."
        ),
        "queued": pending_count,
        "ratings_remaining": remaining,
        "will_rate_up_to": min(will_try, remaining),
        "left_for_later": max(0, pending_count - will_try),
    }


# ── FETCH URL (server-side, SSRF-safe) ─────────────────────
@router.post("/fetch-url")
async def fetch_job_url(
    payload: FetchUrlRequest, request: Request, user=Depends(get_current_user)
):
    enforce_rate_limit(request, "fetch_url")
    page = await fetch_job_page_text(payload.url)
    # Title, company and place only from the page's own data: its bullets are not labels.
    said = await asyncio.to_thread(extract_fields, page["text"])
    return {**page, "salary_text": said["salary_text"], "visa": said["visa"]}


class PastedDescription(BaseModel):
    jd_text: str = Field(max_length=40000)

    @field_validator("jd_text", mode="after")
    @classmethod
    def _full_text(cls, v: str) -> str:
        v = _CTRL.sub("", v).strip()
        if is_incomplete_jd(v):
            raise ValueError("Paste the whole job description, not a preview.")
        return v


@router.post("/{job_id}/description")
async def paste_description(
    job_id: str, payload: PastedDescription, user=Depends(get_current_user)
):
    """Replace a short preview with the text the user copied from the listing. The old score
    and apply pack were made from the preview, so they are dropped."""
    db = get_database()
    user_id = str(user["_id"])
    mine = {
        "_id": ObjectId(job_id) if ObjectId.is_valid(job_id) else None,
        "crawled_by": user_id,
    }
    job = await db.jobs.find_one(
        mine, {"location": 1, "apply_pack_cache": 1, "ratings": 1}
    )
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    change = _pasted_text_change(user_id, payload.jd_text, job.get("location") or "")
    packs, ratings = job.get("apply_pack_cache") or {}, job.get("ratings") or {}
    if packs.get(user_id) and ratings.get(user_id):
        # A pack may hold the user's edits, and opens only with the score it was made for.
        del change["$unset"][f"ratings.{user_id}"]
        change["$set"][f"ratings.{user_id}.text_changed"] = True
    await db.jobs.update_one(mine, change)
    return {"message": "Description saved."}


def _pasted_text_change(
    user_id: str, text: str, location: str, guess_text: str = ""
) -> dict:
    """Mongo update that puts the user's full text in place of a thin one."""
    closes = parse_closing_date(text, location)
    return {
        "$set": {
            "full_text": text,
            "text_key": text_key(text),
            "snippet": text[:400],
            "jd_pasted": True,
            "guess_text": guess_text,
            **({"closes_at": closes} if closes else {}),
        },
        "$unset": {
            f"ratings.{user_id}": "",
            **MADE_FROM_TEXT,
        },
    }


def _is_stub_of(existing: dict, new: dict, user_id: str) -> bool:
    """Was only a stub of this very job saved? The title, employer and city must be the same,
    not only the link: one careers page can be the link of many jobs."""
    return (
        (
            is_short_preview(existing)
            or is_incomplete_jd(existing.get("full_text") or "")
        )
        and not is_incomplete_jd(new["full_text"])
        and not (existing.get("apply_pack_cache") or {}).get(user_id)
        and same_job({**existing, "full_text": ""}, new)
    )


# ── MANUAL JD ────────────────────────────────────────────
@router.post("/parse-text")
async def parse_pasted_job(
    payload: ParseTextRequest, request: Request, user=Depends(get_current_user)
):
    enforce_rate_limit(request, "parse_text")
    """Read title/company/location/salary/visa out of a whole pasted job page.
    Rules first (free). The LLM only runs when title or company is still empty
    and the user has AI token quota left; if it fails we return the rules result."""
    text = payload.text[:20000]
    fields = await asyncio.to_thread(extract_fields, text)
    if (not fields["title"] or not fields["company"]) and len(text) > 200:
        async with credit_hold(user, "parse") as hold:
            if hold.ok:
                found = await llm_title_company(text, str(user["_id"]))
                for k in ("title", "company", "location"):
                    if not fields[k] and found.get(k):
                        fields[k] = found[k]
                        fields["source"] = "llm"
    return fields


@router.get("/{job_id}/listing-status")
async def listing_status(job_id: str, user=Depends(get_current_user)):
    """Liveness check before Build CV: {status: open|closed|unknown}. A closed
    result is stored per user (closed_<uid>_at) so reminders, the bell and
    the Active view drop the job."""
    if not ObjectId.is_valid(job_id):
        raise HTTPException(status_code=404, detail="Job not found")
    db = get_database()
    user_id = str(user["_id"])
    job = await db.jobs.find_one({"_id": ObjectId(job_id), **_user_job_filter(user_id)})
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    result = await check_listing(job.get("url") or "")
    if result == "closed":
        await db.jobs.update_one(
            {"_id": job["_id"]},
            {"$set": {f"closed_{user_id}_at": datetime.now(timezone.utc)}},
        )
    return {"status": result}


@router.post("/{job_id}/still-open")
async def mark_still_open(job_id: str, user=Depends(get_current_user)):
    """Undo for a job wrongly marked closed (by the liveness check or a parsed closing date)."""
    if not ObjectId.is_valid(job_id):
        raise HTTPException(status_code=404, detail="Job not found")
    db = get_database()
    user_id = str(user["_id"])
    res = await db.jobs.update_one(
        {"_id": ObjectId(job_id), **_user_job_filter(user_id)},
        {
            "$unset": {f"closed_{user_id}_at": ""},
            "$set": {f"reopened_{user_id}_at": datetime.now(timezone.utc)},
        },
    )
    if not res.matched_count:
        raise HTTPException(status_code=404, detail="Job not found")
    return {"status": "open"}


@router.post("/manual")
async def add_manual_jd(payload: ManualJD, user=Depends(get_current_user)):
    db = get_database()
    user_id = str(user["_id"])
    if task_running(user, "reset", RESET_STALE_SECONDS):
        raise HTTPException(
            status_code=409,
            detail="Your data is being reset. Add the job in a moment.",
        )

    # No link: the job is known by its title, company and place.
    named = (payload.title, payload.company, payload.location)
    url = payload.url or ":".join(part for part in named if part)

    existing = await find_duplicate_job(
        db,
        user_id=user_id,
        url=url,
        title=payload.title,
        company=payload.company,
        location=payload.location,
        text=payload.jd_text,
    )
    if existing:
        new = {
            "title": payload.title,
            "company": payload.company,
            "location": payload.location,
            "full_text": payload.jd_text,
        }
        if not _is_stub_of(existing, new, user_id):
            raise HTTPException(status_code=409, detail="Job already exists for you.")
        # Here is the real post: fill it in and score it.
        text, old = payload.jd_text, (existing.get("full_text") or "").strip()
        own = existing.get("source") == "manual" or existing.get("jd_pasted")
        if own and old not in text:
            text = f"{text}\n\n{old}"  # the user wrote it: keep it
        change = _pasted_text_change(
            user_id, text, payload.location, payload.guess_text
        )
        if payload.salary_text and not existing.get("salary_text"):
            change["$set"]["salary_text"] = payload.salary_text
        change["$unset"][f"hidden_{user_id}"] = ""  # the user asked for this job
        await db.jobs.update_one({"_id": existing["_id"]}, change)
        return await _score_added_job(db, existing["_id"], user)

    closes = parse_closing_date(payload.jd_text, payload.location)
    doc = {
        "title": payload.title,
        "company": payload.company,
        "url": payload.url,
        "url_hash": hash_url(url),
        "content_fingerprint": content_fingerprint(*named),
        "text_key": text_key(payload.jd_text),
        "snippet": payload.jd_text[:400],
        "full_text": payload.jd_text,
        "location": payload.location,
        "salary_text": payload.salary_text,
        "source": "manual",
        "guess_text": payload.guess_text,
        "query": "manual",
        **({"closes_at": closes} if closes else {}),
        "crawled_at": datetime.now(timezone.utc),
        "crawled_by": str(user["_id"]),
        "ratings": {},
    }

    result = await db.jobs.insert_one(doc)
    return await _score_added_job(db, result.inserted_id, user)


async def _score_added_job(db, job_id: ObjectId, user: dict) -> dict:
    """Score a job the user just added, and answer with the score."""
    user_id = str(user["_id"])
    job_doc = await db.jobs.find_one({"_id": job_id})

    async with credit_hold(user, "rating") as hold:
        if not hold.ok:
            return {
                "message": "Job added but AI token limit reached.",
                "id": str(job_id),
                "detail": hold.message,
            }

        allowed, quota_msg, _ = await check_and_increment_rating(user, jobs_to_rate=1)
        if not allowed:
            usage = await get_user_usage(user_id)
            return {
                "message": "Job added but rating limit reached.",
                "id": str(job_id),
                "detail": quota_msg
                or rating_limit_message(usage.get("rating_limit", 0)),
            }

        rating = await rate_job_for_user(job_doc, user)
        stamp_rating(rating, user)
        hold.failed = not is_billable_rating(rating)

    await db.jobs.update_one({"_id": job_id}, {"$set": {f"ratings.{user_id}": rating}})

    if not is_billable_rating(rating):
        await refund_rating(user_id, 1)

    return {
        "message": "Job added and rated.",
        "id": str(job_id),
        "work_rights_note": rating.get("work_rights_note", ""),
        "score": rating.get("score"),
        "insufficient_info": is_insufficient(rating),
        "verdict": rating.get("verdict"),
        "matched_strengths": rating.get("matched_strengths"),
        "gaps": rating.get("gaps"),
        "rated_by_model": rating.get("rated_by_model"),
    }


# ── RE-RATE A SINGLE JOB (after CV/preferences/skills change) ────
@router.post("/{job_id}/rate")
async def rate_single_job(job_id: str, user=Depends(get_current_user)):
    """Force a fresh rating for one job, bypassing the 'already rated' skip.

    Useful after the user updates their CV, preferences, or skill
    overrides, the old score/verdict on this job may no longer reflect
    their profile.
    """
    db = get_database()
    user_id = str(user["_id"])

    if not ObjectId.is_valid(job_id):  # malformed id: 404, not a 500 from InvalidId
        raise HTTPException(status_code=404, detail="Job not found")
    job_doc = await db.jobs.find_one({"_id": ObjectId(job_id), "crawled_by": user_id})
    if not job_doc:
        raise HTTPException(status_code=404, detail="Job not found")

    # One score at a time per job: a double click or refresh + click must not pay twice.
    task = f"rate_{job_id}"
    if not await claim_task(user_id, task, 180):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This job is already being scored. Wait a moment.",
        )
    try:
        async with credit_hold(user, "rating") as hold:
            if not hold.ok:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=hold.message
                )
            allowed, quota_msg, _ = await check_and_increment_rating(
                user, jobs_to_rate=1
            )
            if not allowed:
                usage = await get_user_usage(user_id)
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=quota_msg
                    or rating_limit_message(usage.get("rating_limit", 0)),
                )

            try:
                rating = await rate_job_for_user(job_doc, user)
            except Exception as e:
                import traceback

                traceback.print_exc()
                await refund_rating(user_id, 1)
                await ai_events.log_event(
                    "ai_failure",
                    operation="rating",
                    user=user,
                    detail=ai_events.brief(e),
                    job_id=job_id,
                )
                raise HTTPException(
                    status_code=500, detail="Re-rating failed. Try again."
                )
            old_rating = (job_doc.get("ratings") or {}).get(user_id)
            kept = keeps_old_rating(old_rating, rating)
            hold.failed = kept or not is_billable_rating(rating)
    finally:
        await release_task(user_id, task)

    if kept:
        await refund_rating(user_id, 1)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"{rating['verdict']} Your old score is kept.",
        )
    stamp_rating(rating, user)
    log_rating_drift(job_id, old_rating, rating)
    await db.jobs.update_one(
        {"_id": ObjectId(job_id)}, {"$set": {f"ratings.{user_id}": rating}}
    )

    if not is_billable_rating(rating):
        await refund_rating(user_id, 1)

    return {
        "message": "Job re-rated.",
        "score": rating.get("score"),
        "insufficient_info": is_insufficient(rating),
        "verdict": rating.get("verdict"),
        "matched_strengths": rating.get("matched_strengths"),
        "gaps": rating.get("gaps"),
        "auto_reject": rating.get("auto_reject"),
        "work_rights_note": rating.get("work_rights_note", ""),
        "structural_mismatch": rating.get("structural_mismatch"),
        "tailoring_tips": rating.get("tailoring_tips"),
        "rated_at": rating.get("rated_at"),
        "rated_by_model": rating.get("rated_by_model"),
    }


# ── RATING FEEDBACK, "did we miss something?" ────
def _shown_score(job: dict, user_id: str) -> int | None:
    """The score the user is looking at, kept with their feedback: the job may be scored
    again later. While it is being scored, the one before."""
    rating = (job.get("ratings") or {}).get(user_id) or {}
    if rating.get("verdict") == RATING_IN_PROGRESS:
        rating = rating.get("before") or {}
    return rating.get("score")


class RatingFeedbackRequest(BaseModel):
    comment: str = ""
    stars: int | None = None


@router.post("/{job_id}/rating-feedback")
async def submit_rating_feedback(
    job_id: str,
    body: RatingFeedbackRequest,
    background_tasks: BackgroundTasks,
    user=Depends(get_current_user),
):
    """Store the user's feedback on a job's AI rating. Future ratings of
    similar jobs retrieve this feedback + stars as calibration context, see
    _retrieve_similar_rated_jobs in services/rating.py. Also (in the
    background, so this response doesn't wait on an LLM call) re-summarizes
    ALL of the user's feedback into standing calibration_notes applied to
    EVERY rating, see services/calibration.py."""
    comment = body.comment.strip()
    stance = stance_of_comment(comment)  # before the tidy step can reword the opening
    stars = body.stars
    if stars is not None and not (1 <= stars <= 5):
        raise HTTPException(status_code=400, detail="stars must be between 1 and 5.")
    if not comment and stars is None:
        raise HTTPException(
            status_code=400, detail="Provide a star rating or a comment."
        )

    db = get_database()
    user_id = str(user["_id"])

    if not ObjectId.is_valid(job_id):  # malformed id: 404, not a 500 from InvalidId
        raise HTTPException(status_code=404, detail="Job not found")
    job_doc = await db.jobs.find_one({"_id": ObjectId(job_id), "crawled_by": user_id})
    if not job_doc:
        raise HTTPException(status_code=404, detail="Job not found")

    if comment:
        async with credit_hold(user, "tidy") as hold:
            if not hold.ok:
                raise HTTPException(status_code=429, detail=hold.message)
            comment = await clean_candidate_text(
                comment, "feedback on an AI job rating", user_id=user_id
            )

    await db.jobs.update_one(
        {"_id": ObjectId(job_id)},
        {
            "$set": {
                f"rating_feedback.{user_id}": {
                    "comment": comment[:1000],
                    "stars": stars,
                    "stance": stance,
                    "score": _shown_score(job_doc, user_id),
                    "created_at": datetime.now(timezone.utc),
                }
            }
        },
    )
    background_tasks.add_task(regenerate_calibration_notes, user_id)
    return {"message": "Feedback saved."}


# ── BRIEF, must be before /{job_id} ─────────────────────
async def _store_fetched_text(db, job: dict, user_id: str, page: dict) -> bool:
    """Replace a thin job's text with the listing's. A score is kept and marked as made
    from the old text; "not enough info" or a failed attempt is not a score and goes, so
    the job can be scored. True when a score was kept."""
    rating = (job.get("ratings") or {}).get(user_id) or {}
    kept = not is_insufficient(rating) and is_billable_rating(rating)
    text = page["text"]
    change = {
        "$set": {
            "full_text": text,
            "guess_text": page["guess_text"],
            "snippet": text[:400],
        }
    }
    change["$unset"] = dict(MADE_FROM_TEXT)
    if kept:
        change["$set"][f"ratings.{user_id}.text_changed"] = True
    else:
        change["$unset"][f"ratings.{user_id}"] = ""
    await db.jobs.update_one({"_id": job["_id"]}, change)
    return kept


def _refreshed_message(kept: bool, then: str) -> str:
    start = "Job description was refreshed from the listing."
    if kept:
        return f"{start} Your old score is kept; score it again to update it. You can now {then}."
    return f"{start} Run Rate now again, then {then}."


@router.get("/{job_id}/brief")
async def get_job_brief(job_id: str, user=Depends(get_current_user)):
    db = get_database()
    user_id = str(user["_id"])

    try:
        job = await db.jobs.find_one({"_id": ObjectId(job_id)})
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid job ID.")

    if not job or job.get("crawled_by") != user_id:
        raise HTTPException(status_code=404, detail="Job not found.")

    rating = job.get("ratings", {}).get(user_id, {})
    if not rating:
        raise HTTPException(
            status_code=400, detail="Job not rated yet. Run /jobs/rate-all first."
        )

    from services.jd_text import enrich_jd_from_url

    if is_incomplete_jd(job.get("full_text", "")):
        enriched = await enrich_jd_from_url(job.get("url", ""))
        if enriched:
            kept = await _store_fetched_text(db, job, user_id, enriched)
            raise HTTPException(
                status_code=409,
                detail=_refreshed_message(kept, "copy the brief"),
            )

    brief = await generate_job_brief(job, user, rating)
    return {"brief": brief}


@router.get("/{job_id}/apply-pack")
async def get_job_apply_pack(
    job_id: str,
    regenerate: bool = False,
    part: str = "all",
    note: str = "",
    confirm_low_score: bool = False,
    user=Depends(get_current_user),
):
    db = get_database()
    user_id = str(user["_id"])

    try:
        job = await db.jobs.find_one({"_id": ObjectId(job_id)})
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid job ID.")

    if not job or job.get("crawled_by") != user_id:
        raise HTTPException(status_code=404, detail="Job not found.")

    rating = job.get("ratings", {}).get(user_id, {})
    if not rating:
        raise HTTPException(
            status_code=400, detail="Job not rated yet. Run Rate now first."
        )

    score = rating.get("score") or 0
    if is_insufficient(rating) and not confirm_low_score:
        raise HTTPException(status_code=400, detail=NO_SCORE_CONFIRM)
    if score < MIN_APPLY_PACK_SCORE and not confirm_low_score:
        raise HTTPException(
            status_code=400,
            detail=(
                f"LOW_SCORE_CONFIRM: Fit is {score}/10 (below {MIN_APPLY_PACK_SCORE}). "
                "Confirm to build anyway - gaps may be large and ATS alignment weaker."
            ),
        )

    from services.jd_text import enrich_jd_from_url

    if is_incomplete_jd(job.get("full_text", "")):
        enriched = await enrich_jd_from_url(job.get("url", ""))
        if enriched:
            kept = await _store_fetched_text(db, job, user_id, enriched)
            raise HTTPException(
                status_code=409,
                detail=_refreshed_message(kept, "request the apply pack"),
            )
        raise HTTPException(
            status_code=400,
            detail="Job description is incomplete. Paste the full JD before using Apply pack.",
        )

    def _sse(event: str, data: dict) -> bytes:
        return f"event: {event}\ndata: {json.dumps(data)}\n\n".encode()

    # Re-clicking "Copy apply pack" for the same job/CV/rating is free, serve
    # the cached pack instead of burning quota + tokens on an identical
    # generation. Cache invalidates itself whenever the rating or CV changes
    # (both already stamped with their own timestamps elsewhere), or the user
    # explicitly asks for a fresh one via ?regenerate=true.
    cv_uploaded_at = (user.get("cv") or {}).get("uploaded_at")
    cached = (job.get("apply_pack_cache") or {}).get(user_id)
    part = part if part in ("all", "cv", "cover") else "all"
    note = (note or "")[:400]
    if part in ("cv", "cover"):
        if not cached or "content" not in cached:
            raise HTTPException(
                status_code=400,
                detail="Generate the full pack first, then rebuild just the CV or letter.",
            )
        regenerate = True
    if not regenerate and _apply_pack_cache_fresh(cached, rating, cv_uploaded_at):
        remaining = await get_remaining_apply_packs(user)
        print(
            f"[apply_pack] cache HIT job={job_id} has_content={bool(cached.get('content'))}",
            flush=True,
        )

        async def cached_stream():
            yield _sse(
                "done",
                {
                    "pack": cached["pack"],
                    "ats": cached["ats"],
                    "apply_packs_remaining": remaining,
                    "cached": True,
                },
            )

        return StreamingResponse(cached_stream(), media_type="text/event-stream")

    task_key = f"{user_id}:{job_id}"
    task = _apply_pack_tasks.get(task_key)
    if task is not None and task.done():
        _apply_pack_tasks.pop(task_key, None)
        task = None

    joining_existing = False
    if task is None:
        claimed = await _claim_apply_pack_generation(db, job_id, user_id)
        if claimed:
            if _user_pack_slots.get(user_id, 0) >= MAX_CONCURRENT_APPLY_PACKS_PER_USER:
                await _release_apply_pack_generation(db, job_id, user_id)
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=(
                        f"Only {MAX_CONCURRENT_APPLY_PACKS_PER_USER} CVs can build at "
                        "once, wait for one to finish, then try again."
                    ),
                )
            _user_pack_slots[user_id] = _user_pack_slots.get(user_id, 0) + 1

            def _free_slot() -> None:
                left = _user_pack_slots.get(user_id, 1) - 1
                if left > 0:
                    _user_pack_slots[user_id] = left
                else:
                    _user_pack_slots.pop(user_id, None)

            hold_id = ""
            try:
                held, hold_msg, hold_id = await reserve_credits(
                    user, "pack" if part == "all" else "pack_part"
                )
                if not held:
                    raise HTTPException(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        detail=hold_msg,
                    )
                if part == "all" and not promos.is_free_pack(hold_id):
                    allowed, message, remaining = await check_and_increment_apply_pack(
                        user
                    )
                    if not allowed:
                        await release_credits(user_id, hold_id)
                        raise HTTPException(
                            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                            detail=message,
                        )
                else:
                    remaining = await get_remaining_apply_packs(user)
            except BaseException:
                _free_slot()  # never leave the slot or the claim behind
                await _release_apply_pack_generation(db, job_id, user_id)
                await release_credits(user_id, hold_id)
                await promos.return_pack(user_id, hold_id)
                raise

            async def _produce() -> dict | None:
                print(
                    f"[apply_pack] cache MISS job={job_id} user={user_id} "
                    f"regenerate={regenerate} cached_keys={list((cached or {}).keys())}",
                    flush=True,
                )
                print(
                    f"[apply_pack] generating job={job_id} user={user_id}", flush=True
                )
                ledger = (
                    start_ledger()
                )  # what this pack charges, so an error can give it back
                if promos.is_free_pack(hold_id):
                    promos.charge_nothing()
                try:
                    result = None
                    # One pack never charges more than 2x its estimate. The rest is absorbed and
                    # logged on the usage rows (the Admin credit report shows it).
                    from services import ai_credits
                    from services.ai_models import chosen_model

                    est = await ai_credits.estimate_credits(
                        "pack", *(await chosen_model(user, "apply_pack"))
                    )
                    cap = ai_credits.start_cap(est["cap"]) if est else None
                    async for kind, payload in generate_apply_pack_stream(
                        job,
                        user,
                        rating,
                        part=part,
                        note=note,
                        previous=(
                            (cached or {}).get("content")
                            if part in ("cv", "cover")
                            else None
                        ),
                        confirm_low_score=confirm_low_score,
                    ):
                        if kind == "done":
                            result = payload
                    if not result or not result.get("content"):
                        raise ValueError(
                            "Apply pack generation finished with no content."
                        )
                    if part in ("cv", "cover") and cached:
                        result["ats"] = _merge_partial_ats(
                            cached.get("ats"), result["ats"]
                        )
                    previous_review = (cached or {}).get("review")
                    if part in ("cv", "cover") and previous_review:
                        # The half not rebuilt keeps the user's decisions.
                        result["review"] = review.carry(
                            part, previous_review, result["review"]
                        )
                        result["content"] = review.apply(result["review"])
                        result["pack"] = format_apply_pack(
                            job, rating, ApplyPackContent(**result["content"]), user
                        )
                    await db.jobs.update_one(
                        {"_id": ObjectId(job_id)},
                        {
                            "$set": {
                                f"apply_pack_cache.{user_id}": {
                                    "review": result.get("review"),
                                    "pack": result["pack"],
                                    "ats": result["ats"],
                                    "content": result["content"],
                                    "rated_at": rating.get("rated_at"),
                                    "cv_uploaded_at": cv_uploaded_at,
                                    "generated_at": datetime.now(timezone.utc),
                                }
                            }
                        },
                    )
                    print(f"[apply_pack] cached job={job_id}", flush=True)
                    result["credits_used"] = sum(e.get("credits", 0) for e in ledger)
                    if cap and cap["absorbed"]:
                        print(
                            f"[apply_pack] cap hit job={job_id}: charged {cap['charged']}, "
                            f"absorbed {cap['absorbed']} credits",
                            flush=True,
                        )
                    return result
                except BaseException as exc:  # a cancelled build gives back too
                    import traceback

                    print(f"[apply_pack] !!! generation failed for job={job_id}: {exc}")
                    traceback.print_exc()
                    await refund_apply_pack(user_id)
                    await promos.return_pack(user_id, hold_id)
                    refunded = await refund_ai_usage(user_id, ledger)
                    await ai_events.log_event(
                        "ai_failure",
                        operation="apply_pack",
                        user=user,
                        detail=f"{ai_events.brief(exc)} (refunded {refunded} credits)",
                        job_id=job_id,
                    )
                    raise
                finally:
                    _free_slot()
                    try:
                        await release_credits(user_id, hold_id)
                        await _release_apply_pack_generation(db, job_id, user_id)
                    finally:  # last: stop_apply_packs waits for what is listed here
                        _apply_pack_tasks.pop(task_key, None)

            task = asyncio.create_task(_produce())
            _apply_pack_tasks[task_key] = task
        else:
            joining_existing = True
            remaining = await get_remaining_apply_packs(user)
            print(f"[apply_pack] waiting for in-flight generation job={job_id}")
            task = asyncio.create_task(
                _wait_for_apply_pack(
                    db,
                    job_id,
                    user_id,
                    rating,
                    cv_uploaded_at,
                    cached if regenerate else None,
                )
            )
    else:
        joining_existing = True
        remaining = await get_remaining_apply_packs(user)
        print(f"[apply_pack] joining in-flight generation job={job_id}")

    async def event_stream():
        yield _sse(
            "stage",
            {
                "stage": "drafting",
                "messages": ["Building your apply pack…"],
            },
        )
        try:
            print(f"[apply_pack] SSE waiting for generation job={job_id}", flush=True)
            result = await asyncio.shield(task)
        except asyncio.CancelledError:
            # Browser refresh/close: keep generation running for the next join.
            if task.cancelled():  # the server is stopping
                yield _sse(
                    "error",
                    {
                        "detail": "The server restarted, so this CV was stopped. "
                        "Nothing was charged. Try again in a minute."
                    },
                )
            return
        except ValueError as exc:
            print(f"[apply_pack] SSE error job={job_id}: {exc}", flush=True)
            yield _sse("error", {"detail": str(exc)})
            return
        except Exception as exc:
            print(f"[apply_pack] SSE failed job={job_id}: {exc}", flush=True)
            yield _sse("error", {"detail": "Failed to generate apply pack. Try again."})
            return
        if not result or not result.get("pack"):
            print(f"[apply_pack] SSE empty result job={job_id}", flush=True)
            yield _sse("error", {"detail": "Failed to generate apply pack. Try again."})
            return
        print(f"[apply_pack] SSE sending done job={job_id}", flush=True)
        yield _sse(
            "done",
            {
                "pack": result["pack"],
                "ats": result["ats"],
                "apply_packs_remaining": remaining,
                "cached": joining_existing,
                "credits_used": (
                    None if joining_existing else result.get("credits_used")
                ),
            },
        )

    return StreamingResponse(event_stream(), media_type="text/event-stream")


async def _get_cached_apply_pack_content(
    job_id: str, user: dict
) -> tuple[dict, ApplyPackContent]:
    """Shared lookup for the two PDF download endpoints: both need an existing
    apply_pack_cache entry (from a prior POST /jobs/{id}/apply-pack) for this
    user+job+CV version, same freshness check as the SSE cached-stream branch."""
    db = get_database()
    user_id = str(user["_id"])
    try:
        job = await db.jobs.find_one({"_id": ObjectId(job_id)})
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid job ID.")
    if not job or job.get("crawled_by") != user_id:
        raise HTTPException(status_code=404, detail="Job not found.")

    rating = job.get("ratings", {}).get(user_id, {})
    cv_uploaded_at = (user.get("cv") or {}).get("uploaded_at")
    cached = (job.get("apply_pack_cache") or {}).get(user_id)
    if (
        not cached
        or "content" not in cached
        or not _apply_pack_cache_fresh(cached, rating, cv_uploaded_at)
    ):
        print(
            f"[apply_pack] PDF cache miss job={job_id} "
            f"cached={bool(cached)} has_content={bool(cached and 'content' in cached)}",
            flush=True,
        )
        raise HTTPException(
            status_code=404,
            detail="No apply pack generated for this job yet. Click Download apply pack first.",
        )
    return job, ApplyPackContent(**cached["content"])


class ReviewAction(BaseModel):
    action: Literal["accept", "edit", "remove"]
    text: str = Field("", max_length=600)


@router.get("/{job_id}/apply-pack/review")
async def get_pack_review(job_id: str, user=Depends(get_current_user)):
    """Each changed or generated sentence of the cached pack, beside its source."""
    job, _ = await _get_cached_apply_pack_content(job_id, user)
    return review.summary(job["apply_pack_cache"][str(user["_id"])].get("review"))


@router.post("/{job_id}/apply-pack/review/seen")
async def mark_pack_review_seen(job_id: str, user=Depends(get_current_user)):
    """The user downloaded from the review screen: later downloads of this pack skip it."""
    job, _ = await _get_cached_apply_pack_content(job_id, user)
    await get_database().jobs.update_one(
        {"_id": job["_id"]},
        {"$set": {f"apply_pack_cache.{str(user['_id'])}.review.seen": True}},
    )
    return {"seen": True}


@router.patch("/{job_id}/apply-pack/review/{item_id}")
async def update_pack_review(
    job_id: str, item_id: str, payload: ReviewAction, user=Depends(get_current_user)
):
    job, _ = await _get_cached_apply_pack_content(job_id, user)
    user_id = str(user["_id"])
    data = job["apply_pack_cache"][user_id].get("review")
    try:
        if not data:
            raise KeyError(item_id)
        review.act(data, item_id, payload.action, payload.text)
    except KeyError:
        raise HTTPException(status_code=404, detail="That line is no longer there.")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    content = review.apply(data)
    pack = format_apply_pack(
        job, job.get("ratings", {}).get(user_id, {}), ApplyPackContent(**content), user
    )
    # ponytail: last write wins; the screen sends one change at a time.
    await get_database().jobs.update_one(
        {"_id": job["_id"]},
        {
            "$set": {
                f"apply_pack_cache.{user_id}.review": data,
                f"apply_pack_cache.{user_id}.content": content,
                f"apply_pack_cache.{user_id}.pack": pack,
            }
        },
    )
    return review.summary(data)


def _header_list(lines: list[str]) -> str:
    """Lines as one header value, JSON in URL encoding. A proxy refuses big headers, so long
    lines are cut short enough for all of them to fit in 2,500 characters."""
    size = 200
    while True:
        cut = [t if len(t) <= size else t[:size].rstrip() + "..." for t in lines]
        value = quote(json.dumps(cut, ensure_ascii=False), safe=" ")
        if len(value) <= 2500 or size <= 10:
            return value
        size //= 2


@router.get("/{job_id}/apply-pack/cv.pdf")
async def get_apply_pack_cv_pdf(job_id: str, user=Depends(get_current_user)):
    print(f"[apply_pack] CV PDF requested job={job_id}", flush=True)
    job, parsed = await _get_cached_apply_pack_content(job_id, user)
    safe = review.protected(
        ((job.get("apply_pack_cache") or {}).get(str(user["_id"])) or {}).get("review")
    )
    try:
        pdf_bytes, overflow, _dropped, pdf_warns = await compile_once(
            (*pdf_key("cv", user, job_id, parsed), *safe.values()),
            lambda: compile_apply_pack_cv_pdf(user, job, parsed, **safe),
        )
    except PdfBusyError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except PdfCompileError as exc:
        print(f"[apply_pack] CV PDF compile failed job={job_id}: {exc}", flush=True)
        raise HTTPException(
            status_code=500,
            detail=exc.public or "Could not compile the CV PDF. Try again.",
        )
    print(
        f"[apply_pack] CV PDF ok job={job_id} bytes={len(pdf_bytes)} "
        f"overflow={overflow} warns={pdf_warns}",
        flush=True,
    )
    filename = suggested_pdf_filename(user, job)
    # Short ASCII codes only (em_dash, empty_extract, …); FE maps to copy.
    from services.apply_pack_backstops import PDF_WARN_CODES

    warn_header = ",".join(c for c in (pdf_warns or []) if c in PDF_WARN_CODES)[:200]
    left_out = [
        w.removeprefix("left_out: ")
        for w in (pdf_warns or [])
        if w.startswith("left_out: ")
    ]
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Apply-Pack-Overflow": "true" if overflow else "false",
            "X-Apply-Pack-Warnings": warn_header,
            "X-Apply-Pack-Left-Out": _header_list(left_out),
            "Access-Control-Expose-Headers": (
                "Content-Disposition, X-Apply-Pack-Overflow, X-Apply-Pack-Warnings, "
                "X-Apply-Pack-Left-Out"
            ),
        },
    )


@router.get("/{job_id}/apply-pack/cover-letter.pdf")
async def get_apply_pack_cover_letter_pdf(job_id: str, user=Depends(get_current_user)):
    print(f"[apply_pack] cover-letter PDF requested job={job_id}", flush=True)
    job, parsed = await _get_cached_apply_pack_content(job_id, user)
    try:
        pdf_bytes = await compile_once(
            pdf_key("cover", user, job_id, parsed),
            lambda: compile_apply_pack_cover_letter_pdf(user, job, parsed),
        )
    except PdfBusyError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except PdfCompileError as exc:
        print(
            f"[apply_pack] cover-letter PDF compile failed job={job_id}: {exc}",
            flush=True,
        )
        raise HTTPException(
            status_code=500,
            detail=exc.public or "Could not compile the cover letter PDF. Try again.",
        )
    print(
        f"[apply_pack] cover-letter PDF ok job={job_id} bytes={len(pdf_bytes)}",
        flush=True,
    )
    filename = suggested_pdf_filename(user, job, suffix="cover_letter")
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ── STATUS, must be before /{job_id} ────────────────────
@router.patch("/{job_id}/status")
async def update_status(
    job_id: str, payload: StatusUpdate, user=Depends(get_current_user)
):
    if payload.status not in VALID_STATUSES:
        raise HTTPException(
            status_code=400, detail=f"Invalid status. Choose from: {VALID_STATUSES}"
        )

    db = get_database()
    user_id = str(user["_id"])

    if not ObjectId.is_valid(job_id):  # malformed id: 404, not a 500 from InvalidId
        raise HTTPException(status_code=404, detail="Job not found")
    job = await db.jobs.find_one({"_id": ObjectId(job_id)})
    if not job or job.get("crawled_by") != user_id:
        raise HTTPException(status_code=404, detail="Job not found.")

    update = {
        f"status_{user_id}": payload.status,
        f"status_at_{user_id}": datetime.now(timezone.utc),
    }
    # Surfaced back on future jobs at the same company, see get_job's past_rejection lookup.
    if payload.status == "REJECTED" and payload.reason and payload.reason.strip():
        update[f"rejection_reason_{user_id}"] = payload.reason.strip()[:500]

    await db.jobs.update_one({"_id": ObjectId(job_id)}, {"$set": update})
    return {"message": "Status updated.", "status": payload.status}


MAX_CHAT_MESSAGE = 4000  # services.job_chat._MAX_MSG; refused, never cut


class JobChatMessage(BaseModel):
    message: str = ""


@router.get("/{job_id}/chat")
async def get_job_chat(job_id: str, user=Depends(get_current_user)):
    db = get_database()
    user_id = str(user["_id"])
    try:
        job = await db.jobs.find_one({"_id": ObjectId(job_id)})
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid job ID.")
    if not job or job.get("crawled_by") != user_id:
        raise HTTPException(status_code=404, detail="Job not found.")
    thread = ((job.get("job_threads") or {}).get(user_id)) or []
    return {"messages": thread}


@router.post("/{job_id}/chat")
async def post_job_chat(
    job_id: str,
    payload: JobChatMessage,
    request: Request,
    user=Depends(get_current_user),
):
    """Fenced per-job assistant. Ownership + token quota + rate limit required."""
    from services.job_chat import (
        append_thread_messages,
        asked_a_question,
        has_prior_reply,
        reply_to_job_chat,
        route_free_reply,
        sanitize_user_message,
    )
    from services.limits import check_and_increment_chat, refund_chat

    enforce_rate_limit(request, "job_chat")

    db = get_database()
    user_id = str(user["_id"])
    try:
        job = await db.jobs.find_one({"_id": ObjectId(job_id)})
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid job ID.")
    if not job or job.get("crawled_by") != user_id:
        raise HTTPException(status_code=404, detail="Job not found.")

    length = len(payload.message.strip())
    if length > MAX_CHAT_MESSAGE:
        raise HTTPException(
            status_code=422,
            detail=f"Your message is {length} characters. The limit is {MAX_CHAT_MESSAGE}.",
        )
    msg = sanitize_user_message(payload.message)
    if not msg:
        raise HTTPException(status_code=400, detail="Message required.")

    rating = (job.get("ratings") or {}).get(user_id) or {}
    # Local / FAQ paths are free; only LLM replies need token quota.
    thread_so_far = ((job.get("job_threads") or {}).get(user_id)) or []
    from services.job_chat import looks_build_pack
    from services.limits import pack_cost_note

    result = route_free_reply(
        msg,
        has_prior_reply=has_prior_reply(thread_so_far),
        asked=asked_a_question(thread_so_far),
        pack_note=await pack_cost_note(user) if looks_build_pack(msg) else "",
    )
    if not result:
        async with credit_hold(user, "chat") as hold:
            if not hold.ok:
                raise HTTPException(status_code=429, detail=hold.message)
            ok, limit_msg = await check_and_increment_chat(user)
            if not ok:
                raise HTTPException(status_code=429, detail=limit_msg)
            chat_ledger = (
                start_ledger()
            )  # what this answer charges, to show it and to refund a failure
            try:
                result = await reply_to_job_chat(
                    job=job, user=user, rating=rating, message=msg
                )
            except Exception as e:
                await refund_chat(user_id)
                await refund_ai_usage(user_id, chat_ledger)
                await ai_events.log_event(
                    "ai_failure", operation="chat", user=user, detail=ai_events.brief(e)
                )
                raise
            if result.get("failed"):
                await refund_chat(user_id)
                await refund_ai_usage(user_id, chat_ledger)
            else:
                result["credits_used"] = sum(e.get("credits", 0) for e in chat_ledger)
    thread = append_thread_messages(
        job,
        user_id,
        [
            {"role": "user", "content": msg},
            {
                "role": "assistant",
                "content": result["reply"],
                "refuse": result.get("refuse"),
                "answers": result.get("answers") or [],
                "grounding": result.get("grounding"),
                "unsupported_claims": result.get("unsupported_claims"),
            },
        ],
    )
    await db.jobs.update_one(
        {"_id": ObjectId(job_id)},
        {"$set": {f"job_threads.{user_id}": thread}},
    )
    return {
        "reply": result["reply"],
        "refuse": result.get("refuse", False),
        "answers": result.get("answers") or [],
        "action": result.get("action"),
        "proposal": result.get("proposal"),
        "grounding": result.get("grounding"),
        "unsupported_claims": result.get("unsupported_claims"),
        "source": result.get("source"),
        "credits_used": result.get("credits_used", 0),
        "messages": thread,
    }


# ── SINGLE JOB, must be last ────────────────────────────
@router.get("/{job_id}")
async def get_job(job_id: str, user=Depends(get_current_user)):
    db = get_database()
    user_id = str(user["_id"])

    try:
        job = await db.jobs.find_one({"_id": ObjectId(job_id)})
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid job ID.")

    if not job or job.get("crawled_by") != user_id:
        raise HTTPException(status_code=404, detail="Job not found.")

    cv_uploaded_at = (user.get("cv") or {}).get("uploaded_at")
    result = _format_job(job, user_id, cv_uploaded_at, age_prefs(user))
    result["full_text"] = job.get("full_text", "")[:3000]
    result["needs_full_text"] = (
        result["short_preview"]
        or result["insufficient_info"]
        or is_incomplete_jd(job.get("full_text") or "")
    )
    result["not_english"] = not looks_english(job.get("full_text") or "")
    cached = (job.get("apply_pack_cache") or {}).get(user_id)
    result["apply_pack_ats"] = (
        (cached or {}).get("ats") if result["apply_pack_ready"] else None
    )

    company = job.get("company")
    if company:
        past_rejection = await db.jobs.find_one(
            {
                "_id": {"$ne": ObjectId(job_id)},
                "crawled_by": user_id,
                "company": {"$regex": f"^{re.escape(company)}$", "$options": "i"},
                f"status_{user_id}": "REJECTED",
                f"rejection_reason_{user_id}": {"$exists": True, "$ne": ""},
            },
            sort=[(f"status_at_{user_id}", -1)],
        )
        if past_rejection:
            result["past_rejection_reason"] = past_rejection.get(
                f"rejection_reason_{user_id}"
            )
            result["past_rejection_title"] = past_rejection.get("title")

    return result


# Reuses the rating_feedback pipeline (services/calibration.py) so a hide
# reason becomes calibration signal exactly like a typed comment would, no
# separate collector needed. "too_senior" is the one the LLM prompt can't
# infer on its own (freelance/junior mismatches are already handled in the
# rating prompt itself, see services/rating.py Step 1.5).
_HIDE_REASON_COMMENTS = {
    "too_senior": "Hid this job: role is too senior for me.",
    "location": "Hid this job: wrong location.",
    "salary": "Hid this job: salary too low.",
    "other": "Hid this job: not a fit.",
}


# Registered before DELETE /{job_id}: otherwise "cleanup" is read as a job id and answers "Invalid job ID."
# ── User-facing bulk cleanup ──────────────────────────────


class UserCleanupRequest(BaseModel):
    filter_type: Literal["old", "by_status", "unrated"]
    older_than_days: int | None = 30
    statuses: list[str] | None = None


def _build_user_cleanup_query(user_id: str, req: UserCleanupRequest) -> dict:
    query: dict = {"crawled_by": user_id}
    if req.filter_type == "old":
        days = max(1, req.older_than_days or 30)
        query["crawled_at"] = {"$lt": datetime.now(timezone.utc) - timedelta(days=days)}
    elif req.filter_type == "by_status":
        # Only Rejected jobs can be picked: applied, saved and offers are never deleted.
        picked = set(req.statuses or ["REJECTED"]) & {"REJECTED"}
        query[f"status_{user_id}"] = {"$in": list(picked)}
    elif req.filter_type == "unrated":
        query[f"ratings.{user_id}"] = {"$exists": False}
    query["$nor"] = cleanup_keeps(user_id, req.filter_type == "by_status")
    return query


@router.post("/cleanup/preview")
async def preview_user_cleanup(req: UserCleanupRequest, user=Depends(get_current_user)):
    db = get_database()
    user_id = str(user["_id"])
    query = _build_user_cleanup_query(user_id, req)
    count = await db.jobs.count_documents(query)
    return {"count": count, "filter_type": req.filter_type}


@router.delete("/cleanup")
async def execute_user_cleanup(req: UserCleanupRequest, user=Depends(get_current_user)):
    db = get_database()
    user_id = str(user["_id"])
    query = _build_user_cleanup_query(user_id, req)
    result = await db.jobs.delete_many(query)
    return {"deleted": result.deleted_count, "filter_type": req.filter_type}


@router.post("/{job_id}/unhide")
async def unhide_job(
    job_id: str, background_tasks: BackgroundTasks, user=Depends(get_current_user)
):
    """Undo "Not for me"."""
    db = get_database()
    user_id = str(user["_id"])
    job = ObjectId.is_valid(job_id) and await db.jobs.find_one(
        {"_id": ObjectId(job_id), "crawled_by": user_id}
    )
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    unset = {f"hidden_{user_id}": ""}
    keep = {f"level_ok_{user_id}": True}  # "Show anyway" for a level-hidden job
    comment = (job.get("rating_feedback") or {}).get(user_id, {}).get("comment")
    hide_reason = comment in _HIDE_REASON_COMMENTS.values()
    if hide_reason:  # an earlier comment it replaced is already gone
        for field in ("comment", "stance", "created_at"):
            unset[f"rating_feedback.{user_id}.{field}"] = ""
    await db.jobs.update_one({"_id": job["_id"]}, {"$unset": unset, "$set": keep})
    if hide_reason:
        background_tasks.add_task(regenerate_calibration_notes, user_id)
    return {"message": "Job restored."}


@router.delete("/{job_id}")
async def hide_job(
    job_id: str,
    background_tasks: BackgroundTasks,
    reason: Literal["too_senior", "location", "salary", "other"] | None = None,
    user=Depends(get_current_user),
):
    db = get_database()
    user_id = str(user["_id"])

    try:
        job = await db.jobs.find_one({"_id": ObjectId(job_id)})
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid job ID.")

    if not job or job.get("crawled_by") != user_id:
        raise HTTPException(status_code=404, detail="Job not found.")

    update: dict = {f"hidden_{user_id}": True}
    if reason:
        # ponytail: overwrites any earlier rating-feedback comment on this job,
        # last reason wins. Fine in practice, nobody leaves feedback then hides.
        update[f"rating_feedback.{user_id}.comment"] = _HIDE_REASON_COMMENTS[reason]
        update[f"rating_feedback.{user_id}.stance"] = ""  # not about the old comment
        update[f"rating_feedback.{user_id}.created_at"] = datetime.now(timezone.utc)
        if not (job.get("rating_feedback") or {}).get(user_id, {}).get("stars"):
            # stars given earlier stay with the score they were given for
            update[f"rating_feedback.{user_id}.score"] = _shown_score(job, user_id)
    await db.jobs.update_one({"_id": ObjectId(job_id)}, {"$set": update})
    if reason:
        background_tasks.add_task(regenerate_calibration_notes, user_id)
    return {"message": "Job hidden."}
