"""
JSearch (OpenWeb Ninja), endpoint /jsearch/search-v2. Aggregates Google for Jobs, so it covers
LinkedIn, Indeed, Glassdoor and company pages in one call.

The free plan is 200 requests a month, so every request goes through the shared cache (24 h),
`jsearch_budget.reserve` (atomic, monthly hard stops, daily limit for extra roles) and is logged.
The primary role is searched in EVERY active location first, whatever the budget. Source name
stored on jobs: "jsearch".
"""

import re
from datetime import datetime, timedelta, timezone

import httpx
from bson import ObjectId

from config import settings
from database import get_database
from services import jsearch_budget, search_cache, search_plan
from services import source_errors as se
from services.jd_text import is_incomplete_jd
from services.job_dedup import content_fingerprint, hash_url, insert_job_if_new
from services.markets import search_locations
from services.countries import code_in_text
from services.job_match import build_search_terms, is_relevant_job
from services.markets import _US_CODES, _US_STATES

BASE_URL = "https://api.openwebninja.com/jsearch"
SOURCE = "jsearch"
CACHE_MAX_AGE = 24 * 3600  # scheduled and manual searches alike


MonthlyCapReached = search_plan.MonthlyCapReached  # this month's call budget is spent


def _headers() -> dict:
    return {"x-api-key": settings.openwebninja_api_key}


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


def _looks_american(location: str) -> bool:
    """ "Austin, TX" or "Santa Fe, New Mexico": a US place whose words also name another country."""
    words = " ".join(re.findall(r"[a-z]+", location.lower()))
    if any(f" {state} " in f" {words} " for state in _US_STATES - {"georgia"}):
        return True
    return any(code in _US_CODES for code in re.findall(r",\s*([A-Z]{2})\b", location))


def country_code(location: str) -> str:
    """The ISO country JSearch should search. Only services.countries.ISO_CODES is used (through
    code_in_text), never Indeed's list. A US place stays "us"; a place with no country is "us".
    """
    return ("us" if _looks_american(location) else code_in_text(location)) or "us"


def _query(term: str, location: str) -> str:
    loc = re.sub(r"\s+", " ", location).strip()
    return f"{term} in {loc}" if loc else term


async def crawl_jobs_for_user_jsearch(
    user: dict,
    max_stored: int | None = None,
    cache_max_age: int = CACHE_MAX_AGE,  # ignored: JSearch answers are kept 24 h for everyone
    trigger: str = "scheduled",
) -> dict:
    if not settings.openwebninja_api_key:
        print("[jsearch] SKIPPED - OPENWEBNINJA_API_KEY not set in server .env")
        return {"found": 0, "stored": 0, "skipped": 0, "errors": []}
    if max_stored is not None and max_stored <= 0:
        return {"found": 0, "stored": 0, "skipped": 0, "errors": []}

    db = get_database()
    fresh = await db.users.find_one({"_id": ObjectId(user["_id"])})
    if fresh:
        user = fresh
    user_id = str(user["_id"])

    terms = build_search_terms(user)
    locations = search_locations(user)
    # Primary role in every location first, then other roles and skills (term-major order).
    pairs = [(t, loc) for t in terms for loc in locations]
    # Extra roles only with what today's allowance leaves after every location's main search.
    extras = search_plan.ExtraBudget(
        await jsearch_budget.extra_allowance(len(locations))
    )
    manual = trigger == "manual"
    capped = False  # the month is used up: serve the cache, make no real call

    found = stored = skipped = 0
    errors: list[dict] = []

    def _at_cap(limit: int | None) -> bool:
        return limit is not None and stored >= limit

    async with httpx.AsyncClient(timeout=20) as client:
        for i, (term, raw_location) in enumerate(pairs):
            if search_plan.is_extra(term, terms):
                limit = max_stored
                if _at_cap(limit):
                    break
            else:  # the primary role: every location gets a share of the cap
                limit = search_plan.place_limit(max_stored, stored, len(locations) - i)
            country = country_code(raw_location)
            query = _query(term, raw_location)

            call = {
                "tier": "cache",
                "status": None,
            }  # becomes free or paid on a real request

            async def _fetch(query=query, country=country, term=term, call=call):
                # Counted here, not before the cache lookup: a cached answer costs no request.
                is_extra = search_plan.is_extra(term, terms)
                if is_extra:
                    extras.take()
                if capped:
                    raise MonthlyCapReached()
                call["tier"] = await jsearch_budget.reserve(
                    user_id, extra=is_extra, manual=manual
                )
                resp = await client.get(
                    f"{BASE_URL}/search-v2",
                    headers=_headers(),
                    params={
                        "query": query,
                        "num_pages": "1",
                        "country": country,
                        "date_posted": "month",
                    },
                )
                call["status"] = resp.status_code
                resp.raise_for_status()
                return resp.json()

            async def _log(
                ok, returned=0, new=0, query=query, country=country, call=call
            ):
                await jsearch_budget.log_request(
                    user_id=user_id,
                    location=raw_location,
                    country=country,
                    query=query,
                    trigger=trigger,
                    ok=ok,
                    status=call["status"],
                    jobs_returned=returned,
                    jobs_new=new,
                    tier=call["tier"],
                )

            try:
                data = await search_cache.cached_fetch(
                    SOURCE, (query, country), _fetch, CACHE_MAX_AGE
                )
            except (search_plan.ExtraCallsUsed, jsearch_budget.DailyLimit):
                continue  # cached pairs after this one are still free
            except MonthlyCapReached:
                if not capped:
                    print(
                        "[jsearch] monthly request cap reached; serving cached results only"
                    )
                    # No mail: the admin sees this on the Job search usage page.
                capped = True
                continue  # the rest of the cache is still served
            except httpx.HTTPStatusError as e:
                kind = se.classify_exception(e)
                print(f"[jsearch] HTTP {e.response.status_code} for '{query}'")
                se.add_error(errors, SOURCE, kind)
                await _log(False)
                if kind in se.STOP_KINDS:
                    break
                continue
            except Exception as e:
                print(f"[jsearch] Error for '{query}': {type(e).__name__}")
                se.add_error(errors, SOURCE, se.NETWORK)
                await _log(False)
                continue

            stored_before = stored
            for job in _jobs_of(data):
                if _at_cap(limit):
                    break
                found += 1
                url = job.get("job_apply_link") or ""
                text = job.get("job_description") or ""
                if not url or is_incomplete_jd(text):
                    skipped += 1
                    continue
                posted = _posted_at(job)
                if _too_old(posted) or not is_relevant_job(text, user):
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
            await _log(True, len(_jobs_of(data)), stored - stored_before)

    return {"found": found, "stored": stored, "skipped": skipped, "errors": errors}
