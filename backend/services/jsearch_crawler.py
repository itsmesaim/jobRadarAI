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
from time import monotonic

import httpx
from bson import ObjectId

from config import settings
from database import get_database
from services import jsearch_budget, search_cache, search_plan
from services import source_errors as se
from services.jd_text import is_incomplete_jd
from services.job_dedup import content_fingerprint, hash_url, insert_job_if_new
from services.markets import home_search, location_ok, markets_of, search_locations
from services.countries import ISO_CODES, code_in_text, country_from_source
from services.job_age import age_prefs, listing_age
from services.job_match import build_search_terms, is_relevant_job
from services.markets import _US_CODES, _US_STATES

BASE_URL = "https://api.openwebninja.com/jsearch"
SOURCE = "jsearch"
CACHE_MAX_AGE = 24 * 3600  # scheduled and manual searches alike
# The provider's help page asks for 60 s: most answers take up to 15 s, some longer.
# A timed-out request is not sent again, because it may have been counted already.
REQUEST_TIMEOUT = 60
# No new request after this, so the last one still ends inside the browser's 300 s wait.
RUN_SECONDS = 200


MonthlyCapReached = search_plan.MonthlyCapReached  # this month's call budget is spent


def _headers() -> dict:
    return {"x-api-key": settings.openwebninja_api_key}


def _jobs_of(data: dict) -> list[dict]:
    """search-v2 answers {"data": {"jobs": [...], "cursor": ...}}; the old shape was a bare list."""
    d = (data or {}).get("data") or []
    return (d.get("jobs") or []) if isinstance(d, dict) else d


def _country_of(job: dict) -> str:
    """JSearch's own country for the job ("IN"), as our name for it, or "" when unsaid."""
    return country_from_source(job.get("job_country"))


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


def _remote_country(user: dict) -> str:
    """A remote search has no place of its own: search the user's first enabled country."""
    for card in markets_of(user):
        if card.get("active", True) and card["country"] != "Remote":
            return ISO_CODES.get(card["country"], "us")
    return "us"


# "60,000.0" and "60,000.00", but not "60.000", where the dot marks thousands.
_ZERO_DECIMALS = re.compile(r"(?<=\d)\.0{1,2}(?!\d)")
# "85000", "60K - 80K": no currency and no period, so nobody can tell what it means.
_BARE_NUMBER = re.compile(r"(?:[\d\s.,+/\-\u2013\u2014]|[km]\b|\bto\b)*", re.I)


def _salary_text(job: dict) -> str:
    """The pay as the source words it, else built from its numbers. Never a bare number."""
    for k in ("job_salary_string", "job_salary"):
        text = job.get(k)
        if isinstance(text, str) and not _BARE_NUMBER.fullmatch(text):
            return _ZERO_DECIMALS.sub("", text).strip()

    def amounts_of(*keys):
        return [
            _ZERO_DECIMALS.sub("", f"{round(n, 2):,}")
            for k in keys
            if isinstance(n := job.get(k), (int, float)) and n > 0
        ]

    amounts = amounts_of("job_min_salary", "job_max_salary") or amounts_of("job_salary")
    currency = str(job.get("job_salary_currency") or "").strip()
    period = str(job.get("job_salary_period") or "").strip().lower()
    if not amounts or not (currency or period):
        return ""
    return " ".join(
        p
        for p in (
            currency,
            " - ".join(dict.fromkeys(amounts)),
            f"per {period}" if period else "",
        )
        if p
    )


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
    searched = False  # any answer, live or cached: only then is the user charged

    found = stored = skipped = new_old = 0
    old_days = age_prefs(user)["old"]
    errors: list[dict] = []

    def _at_cap(limit: int | None) -> bool:
        return limit is not None and stored >= limit

    stop_at = monotonic() + RUN_SECONDS
    async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT) as client:
        for i, (term, raw_location) in enumerate(pairs):
            if search_plan.is_extra(term, terms):
                limit = max_stored
                if _at_cap(limit):
                    break
            else:  # the primary role: every location gets a share of the cap
                limit = search_plan.place_limit(max_stored, stored, len(locations) - i)
            remote_only = raw_location == "Remote"
            country = (
                _remote_country(user) if remote_only else country_code(raw_location)
            )
            query = _query(term, raw_location)

            call = {
                "tier": "cache",
                "status": None,
            }  # becomes free or paid on a real request

            async def _fetch(
                query=query,
                country=country,
                term=term,
                call=call,
                remote_only=remote_only,
            ):
                # Counted here, not before the cache lookup: a cached answer costs no request.
                is_extra = search_plan.is_extra(term, terms)
                if monotonic() > stop_at:
                    if is_extra:
                        raise search_plan.ExtraCallsUsed()
                    raise httpx.PoolTimeout("no time left in this run")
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
                        **({"work_from_home": "true"} if remote_only else {}),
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
                    SOURCE,
                    (query, country, *(["work_from_home"] if remote_only else [])),
                    _fetch,
                    CACHE_MAX_AGE,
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

            searched = True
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
                title = job.get("job_title") or "Unknown Role"
                if _too_old(posted) or not is_relevant_job(title, text, user):
                    skipped += 1
                    continue
                company = job.get("employer_name") or ""
                country_name = _country_of(job)
                location = _location_of(job, "")
                remote = bool(job.get("job_is_remote"))
                if not location_ok(user, location, country_name, remote):
                    skipped += 1
                    continue
                location = location or country_name or "Remote"
                doc = {
                    "title": title,
                    "url": url,
                    "url_hash": hash_url(url),
                    "content_fingerprint": content_fingerprint(
                        title, company, location
                    ),
                    "snippet": text[:400],
                    "salary_text": _salary_text(job),
                    "full_text": text,
                    "company": company,
                    "location": location,
                    "source": SOURCE,
                    "query": term,
                    "search_location": home_search(
                        user, raw_location, location, country_name
                    ),
                    "crawled_at": datetime.now(timezone.utc),
                    "posted_at": posted,
                    "crawled_by": user_id,
                    "ratings": {},
                }
                if await insert_job_if_new(db, doc):
                    stored += 1
                    if listing_age(doc)[0] >= old_days:
                        new_old += 1  # stored, but it opens in Old jobs: say so
                else:
                    skipped += 1
            await _log(True, len(_jobs_of(data)), stored - stored_before)

    return {
        "found": found,
        "stored": stored,
        "skipped": skipped,
        "new_old": new_old,
        "errors": errors,
        "searched": searched,
    }
