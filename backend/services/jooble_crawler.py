"""
Jooble crawler service.
POST-based API, returns structured job data covering Ireland directly.
Free tier: 500 requests total (not per day) - use deliberately.

Docs: https://jooble.org/api/about
"""

import asyncio
import html
import re
from datetime import datetime, timezone, timedelta

import httpx
from bson import ObjectId

from config import settings
from database import get_database
from services.markets import search_locations
from services.cv_parser import flatten_skills, search_skills_from_cv
from services import api_quota, search_cache, search_plan
from services import source_errors as se
from services.job_age import DEAD_LISTING_MARKERS, is_stale
from services.job_dedup import (
    content_fingerprint,
    hash_url,
    insert_job_if_new,
    job_exists_for_user,
)

JOOBLE_BASE = "https://jooble.org/api"

# "updated" is Jooble's index refresh time, not the real posting date - use it
# for the staleness filter below but never as posted_at.
# Expired postings on most boards redirect (200 OK) to a generic page instead
# of 404ing, so check the scraped page for that fallback page's phrases.
_DEAD_LISTING_MARKERS = DEAD_LISTING_MARKERS  # shared with the Build CV liveness check


def _build_search_terms(user: dict) -> list[str]:
    roles = [
        r.strip()
        for r in [user.get("primary_role"), *(user.get("secondary_roles") or [])]
        if r and str(r).strip()
    ]
    level = user.get("experience_level")
    if level in ("intern", "graduate"):
        roles = [role if level in role.lower() else f"{level} {role}" for role in roles]

    key_skills = user.get("key_skills", [])
    if not key_skills:
        cv = user.get("cv", {})
        structured = cv.get("structured", {})
        key_skills = search_skills_from_cv(structured.get("skills", []))

    terms = []
    for role in roles:
        terms.append(role)
        if key_skills:
            for skill in key_skills[:3]:
                terms.append(f"{role} {skill}")
            if len(key_skills) >= 2:
                terms.append(f"{key_skills[0]} {key_skills[1]} {role}")
    if not roles:
        terms.extend(key_skills[:5])

    seen = set()
    unique = []
    for t in terms:
        if t not in seen:
            seen.add(t)
            unique.append(t)
    return unique[:12]


def _clean_html(text: str) -> str:
    # Strip, decode all entities, strip again: Greenhouse sends its content
    # HTML-escaped ("&lt;p&gt;"), which only becomes real tags after decoding.
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = re.sub(r"<[^>]+>", " ", html.unescape(text))
    return re.sub(r"\s+", " ", text).strip()


def _mentions(term: str, text: str) -> bool:
    """Whole-word, case-insensitive match: "Go" must not match "good"/"google".
    A plural s/es is allowed ("API" matches "APIs"); symbols stay literal
    ("C++", "C#", ".NET", "Node.js")."""
    term = (term or "").strip().lower()
    if not term:
        return False
    pattern = rf"(?<![a-z0-9]){re.escape(term)}(?:e?s)?(?![a-z0-9])"
    return re.search(pattern, text.lower()) is not None


async def crawl_jobs_for_user_jooble(
    user: dict,
    max_stored: int | None = None,
    cache_max_age: int = search_cache.AUTO_MAX_AGE,
) -> dict:
    db = get_database()

    # always fetch fresh preferences
    fresh_user = await db.users.find_one({"_id": ObjectId(user["_id"])})
    if fresh_user:
        user = fresh_user

    search_terms = _build_search_terms(user)
    locations = search_locations(user)

    # normalize "remote" to empty string (Jooble = worldwide when blank)
    def _jooble_location(loc: str) -> str:
        if (
            "remote" in loc.lower()
            or "worldwide" in loc.lower()
            or "global" in loc.lower()
        ):
            return ""
        return loc

    found = 0
    stored = 0
    skipped = 0
    errors: list[dict] = []
    dead = False  # quota / rate limit / auth: stop calling this source

    if not settings.jooble_enabled:
        return {"found": 0, "stored": 0, "skipped": 0, "errors": errors}

    if not settings.jooble_api_key:
        print("[jooble] SKIPPED - JOOBLE_API_KEY not set in server .env")
        se.add_error(errors, "jooble", se.MISSING_KEY)
        return {"found": 0, "stored": 0, "skipped": 0, "errors": errors}

    def _at_cap(limit: int | None) -> bool:
        return dead or (limit is not None and stored >= limit)

    extras = search_plan.ExtraBudget()  # real calls beyond the primary role this run
    capped = False  # the month is used up: serve the cache, make no real call
    searched = False  # any answer, live or cached

    async with httpx.AsyncClient(timeout=15) as client:
        for term in search_terms:
            if dead:
                break
            for i, raw_location in enumerate(locations):
                if search_plan.is_extra(term, search_terms):
                    limit = max_stored
                else:  # the primary role: every location gets a share of the cap
                    limit = search_plan.place_limit(
                        max_stored, stored, len(locations) - i
                    )
                if _at_cap(limit):
                    break
                jooble_loc = _jooble_location(raw_location)

                async def _fetch(term=term, jooble_loc=jooble_loc):
                    # Counted here, not before the cache lookup: a cached answer costs no call.
                    if search_plan.is_extra(term, search_terms):
                        extras.take()
                    if capped or not await api_quota.reserve(
                        "jooble", settings.jooble_monthly_cap
                    ):
                        raise search_plan.MonthlyCapReached()
                    await asyncio.sleep(1.5)
                    resp = await client.post(
                        f"{JOOBLE_BASE}/{settings.jooble_api_key}",
                        json={
                            "keywords": term,
                            "location": jooble_loc,
                            "ResultOnPage": "10",
                        },
                    )
                    resp.raise_for_status()
                    return resp.json()

                try:
                    data = await search_cache.cached_fetch(
                        "jooble", (term, jooble_loc), _fetch, cache_max_age
                    )
                except search_plan.ExtraCallsUsed:
                    continue  # cached pairs after this one are still free
                except search_plan.MonthlyCapReached:
                    if not capped:
                        print(
                            f"[jooble] monthly cap of {settings.jooble_monthly_cap} calls reached; "
                            "serving cached results only"
                        )
                        await se.alert_monthly_cap("jooble")
                    capped = True
                    continue  # the rest of the cache is still served
                except Exception as e:
                    print(f"[jooble] Error for '{term}' @ '{raw_location}': {e}")
                    kind = se.classify_exception(e)
                    se.add_error(errors, "jooble", kind)
                    dead = kind in se.STOP_KINDS
                    if dead:
                        break
                    continue

                searched = True
                # Jooble doesn't sort by date - newest first so the
                # per-cycle stored cap doesn't fill up with stale postings.
                jobs = sorted(
                    data.get("jobs", []),
                    key=lambda j: j.get("updated") or j.get("created") or "",
                    reverse=True,
                )
                for job in jobs:
                    if _at_cap(limit):
                        break
                    found += 1
                    url = job.get("link", "")
                    title = job.get("title", "Unknown Role")
                    company = job.get("company", "")
                    user_id = str(user["_id"])

                    if await job_exists_for_user(
                        db,
                        user_id=user_id,
                        url=url,
                        title=title,
                        company=company,
                        location=job.get("location", raw_location),
                    ):
                        skipped += 1
                        continue

                    url_hash = hash_url(url)

                    # skip if Jooble hasn't touched this listing in a while
                    updated_str = job.get("updated", "")
                    if updated_str:
                        try:
                            job_date = datetime.fromisoformat(
                                updated_str.replace("Z", "+00:00")
                            )
                            if job_date < datetime.now(timezone.utc) - timedelta(
                                days=settings.max_job_age_days
                            ):
                                skipped += 1
                                continue
                        except (ValueError, TypeError):
                            pass

                    snippet = _clean_html(job.get("snippet", ""))
                    full_text = await _fetch_full_text(client, url) or snippet

                    if len(full_text) < 100:
                        skipped += 1
                        continue

                    # Jooble's "updated" is an index refresh; the JD text often
                    # still says "posted 5 weeks ago".
                    if is_stale({"snippet": snippet, "full_text": full_text}):
                        skipped += 1
                        continue

                    # Expired listings on most boards redirect (200 OK) to a
                    # generic page instead of 404ing - catch that here so a
                    # dead posting doesn't get stored and shown as live.
                    if any(
                        marker in full_text.lower() for marker in _DEAD_LISTING_MARKERS
                    ):
                        skipped += 1
                        continue

                    # === Relevance filter to avoid non-relevant jobs (saves tokens later) ===
                    if not _is_relevant_job(full_text, snippet, user):
                        skipped += 1
                        continue

                    # No true posted date from Jooble, leave unset so the UI
                    # falls back to "Pulled" (crawled_at) instead of faking it.
                    posted_at = None

                    doc = {
                        "title": title,
                        "url": url,
                        "url_hash": url_hash,
                        "content_fingerprint": content_fingerprint(
                            title, company, job.get("location", raw_location)
                        ),
                        "snippet": snippet[:400],
                        "full_text": full_text,
                        "company": job.get("company", ""),
                        "location": job.get("location", raw_location),
                        "salary_text": job.get("salary", ""),
                        "source": "jooble",
                        "query": term,
                        "search_location": raw_location,
                        "crawled_at": datetime.now(timezone.utc),
                        "posted_at": posted_at,
                        "crawled_by": str(user["_id"]),
                        "ratings": {},
                    }

                    if not await insert_job_if_new(
                        db, doc
                    ):  # another scraper stored it
                        skipped += 1
                        continue
                    stored += 1
                    print(
                        f"[jooble] Stored: {doc['title']} @ {doc['company']} ({raw_location})"
                    )

    return {
        "found": found,
        "stored": stored,
        "skipped": skipped,
        "errors": errors,
        "searched": searched,
    }


def _is_relevant_job(
    full_text: str, snippet: str, user: dict, cv_embedding: list = None
) -> bool:
    """Keyword-based relevance gate before storing."""
    text = (full_text + " " + snippet).lower()

    key_skills = user.get("key_skills", [])
    if not key_skills:
        cv = user.get("cv", {})
        structured = cv.get("structured", {})
        all_skills = flatten_skills(structured.get("skills", []))
        skip = {"HTML5", "CSS3", "Git / GitHub", "Postman", "Agile / Scrum"}
        key_skills = [s for s in all_skills if s not in skip][:5]

    if key_skills:
        matches = sum(1 for sk in key_skills if _mentions(sk, text))
        role = user.get("primary_role", "").lower()
        if matches == 0 and (not role or not _role_mentioned(role, text)):
            return False

    return True


# Words that say nothing about the kind of job ("full" is in "full-time").
_GENERIC_ROLE_WORDS = {
    "full", "time", "part", "senior", "junior", "lead", "staff", "principal",
    "stack", "remote", "associate",
}  # fmt: skip


def _role_mentioned(role: str, text: str) -> bool:
    """The whole role phrase, else its first distinctive word ("developer" for "Full
    Stack Developer"). Never "full": that matched every "full-time" posting."""
    role = (role or "").strip().lower()
    if not role:
        return False
    if _mentions(role, text):
        return True
    for word in re.findall(r"[a-z0-9+#.]+", role):
        if len(word) >= 4 and word not in _GENERIC_ROLE_WORDS:
            return _mentions(word, text)
    return False


async def _fetch_full_text(client: httpx.AsyncClient, url: str) -> str:
    try:
        headers = {
            "User-Agent": f"Mozilla/5.0 (compatible; {settings.app_name.replace(' ', '')}Bot/1.0)"
        }
        # Listing URLs are third-party: validate every redirect hop (SSRF), the
        # page text gets stored and shown to the user.
        from services.url_fetch import get_page

        # 4 bytes a character at most: the 20000 characters used below all arrive.
        status, html = await get_page(client, url, 80_000, headers=headers, timeout=10)
        if status == 200:
            return _clean_html(html[:20000])[:8000]
    except Exception:
        pass
    return ""
