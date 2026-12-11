"""
JSearch (RapidAPI, letscrape) crawler, endpoint /search-v2. Aggregates Google for Jobs, so it covers LinkedIn, Indeed,
Glassdoor and company pages in one call.

The free plan is small, so each run is capped (`jsearch_max_calls`) and every call goes through the
shared search cache. Source name stored on jobs: "jsearch".
"""

import re
from datetime import datetime, timedelta, timezone

import httpx
from bson import ObjectId

from config import settings
from database import get_database
from services import api_quota, search_cache
from services import source_errors as se
from services.jd_text import is_incomplete_jd
from services.job_dedup import content_fingerprint, hash_url, insert_job_if_new
from services.jobsapi_indeed_crawler import (
    _build_search_terms,
    _detect_country_code,
    _is_relevant_job,
)

BASE_URL = "https://jsearch.p.rapidapi.com"
HOST = "jsearch.p.rapidapi.com"
SOURCE = "jsearch"


class MonthlyCapReached(Exception):
    """This month's call budget is spent. Not an error to show users."""


def _headers() -> dict:
    return {"X-RapidAPI-Key": settings.jsearch_key, "X-RapidAPI-Host": HOST}


def _jobs_of(data: dict) -> list[dict]:
    """search-v2 answers {"data": {"jobs": [...], "cursor": ...}}; the old shape was a bare list."""
    d = (data or {}).get("data") or []
    return (d.get("jobs") or []) if isinstance(d, dict) else d


def _location_of(job: dict, fallback: str) -> str:
    if job.get("job_location"):
        return str(job["job_location"])
    parts = [job.get("job_city"), job.get("job_state"), job.get("job_country")]
    text = ", ".join(str(p) for p in parts if p)
    if job.get("job_is_remote") and not text:
        return "Remote"
    return text or fallback


def _posted_at(job: dict) -> str | None:
    raw = job.get("job_posted_at_datetime_utc")
    if not raw:
        return None
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00")).isoformat()
    except ValueError:
        return None


def _too_old(posted_iso: str | None) -> bool:
    if not posted_iso:
        return False
    cutoff = datetime.now(timezone.utc) - timedelta(days=settings.max_job_age_days)
    return datetime.fromisoformat(posted_iso) < cutoff


def _query(term: str, location: str) -> str:
    loc = re.sub(r"\s+", " ", location).strip()
    return f"{term} in {loc}" if loc else term


async def crawl_jobs_for_user_jsearch(
    user: dict,
    max_stored: int | None = None,
    cache_max_age: int = search_cache.AUTO_MAX_AGE,
) -> dict:
    if not settings.jsearch_key:
        print("[jsearch] SKIPPED - JSEARCH_KEY not set in server .env")
        return {"found": 0, "stored": 0, "skipped": 0, "errors": []}
    if max_stored is not None and max_stored <= 0:
        return {"found": 0, "stored": 0, "skipped": 0, "errors": []}

    db = get_database()
    fresh = await db.users.find_one({"_id": ObjectId(user["_id"])})
    if fresh:
        user = fresh
    user_id = str(user["_id"])

    terms = _build_search_terms(user)
    locations = [x for x in (user.get("preferred_locations") or []) if str(x).strip()]
    # ponytail: first terms x first locations until the call cap; smarter spreading if the plan grows
    pairs = [(t, loc) for t in terms for loc in locations][: settings.jsearch_max_calls]

    found = stored = skipped = 0
    errors: list[dict] = []

    def _at_cap() -> bool:
        return max_stored is not None and stored >= max_stored

    async with httpx.AsyncClient(timeout=20) as client:
        for term, raw_location in pairs:
            if _at_cap():
                break
            country = _detect_country_code(raw_location)
            query = _query(term, raw_location)

            async def _fetch(query=query, country=country):
                # Counted here, not before the cache lookup: a cached answer costs no call.
                if not await api_quota.reserve(SOURCE, settings.jsearch_monthly_cap):
                    raise MonthlyCapReached()
                resp = await client.get(
                    f"{BASE_URL}/search-v2",
                    headers=_headers(),
                    params={
                        "query": query,
                        "page": "1",
                        "num_pages": "1",
                        "country": country,
                        "date_posted": "month",
                    },
                )
                resp.raise_for_status()
                return resp.json()

            try:
                data = await search_cache.cached_fetch(
                    SOURCE, (query, country), _fetch, cache_max_age
                )
            except MonthlyCapReached:
                print(
                    f"[jsearch] skipped: monthly cap of {settings.jsearch_monthly_cap} calls reached"
                )
                break
            except httpx.HTTPStatusError as e:
                kind = se.classify_exception(e)
                print(f"[jsearch] HTTP {e.response.status_code} for '{query}'")
                se.add_error(errors, SOURCE, kind)
                if kind in se.STOP_KINDS:
                    break
                continue
            except Exception as e:
                print(f"[jsearch] Error for '{query}': {type(e).__name__}")
                se.add_error(errors, SOURCE, se.NETWORK)
                continue

            for job in _jobs_of(data):
                if _at_cap():
                    break
                found += 1
                url = job.get("job_apply_link") or ""
                text = job.get("job_description") or ""
                if not url or is_incomplete_jd(text):
                    skipped += 1
                    continue
                posted = _posted_at(job)
                if _too_old(posted) or not _is_relevant_job(text, user):
                    skipped += 1
                    continue
                title = job.get("job_title") or "Unknown Role"
                company = job.get("employer_name") or ""
                location = _location_of(job, raw_location)
                doc = {
                    "title": title,
                    "url": url,
                    "url_hash": hash_url(url),
                    "content_fingerprint": content_fingerprint(
                        title, company, location
                    ),
                    "snippet": text[:400],
                    "full_text": text,
                    "company": company,
                    "location": location,
                    "source": SOURCE,
                    "query": term,
                    "search_location": raw_location,
                    "crawled_at": datetime.now(timezone.utc),
                    "posted_at": posted,
                    "crawled_by": user_id,
                    "ratings": {},
                }
                if await insert_job_if_new(db, doc):
                    stored += 1
                else:
                    skipped += 1

    return {"found": found, "stored": stored, "skipped": skipped, "errors": errors}
