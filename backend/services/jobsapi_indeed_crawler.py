"""
JobsAPI (RapidAPI - jobs-api14) Indeed crawler.
Paid tier: $10/mo, 20,000 calls - Ireland supported via countryCode=ie.
Docs: rapidapi.com/Pat92/api/jobs-api14
"""

import asyncio
import re
from datetime import datetime, timedelta, timezone

import httpx
from bson import ObjectId

from config import settings
from database import get_database
from services import search_cache, search_plan
from services import source_errors as se
from services.markets import search_locations
from services.cv_parser import flatten_skills, search_skills_from_cv
from services.jooble_crawler import _mentions
from services.jd_text import MIN_JD_LENGTH, is_incomplete_jd
from services.job_dedup import (
    content_fingerprint,
    find_duplicate_job,
    hash_url,
    insert_job_if_new,
)

BASE_URL = "https://jobs-api14.p.rapidapi.com"
MIN_CONTENT_LENGTH = MIN_JD_LENGTH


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
                terms.append(f"{key_skills[0]} {key_skills[1]} developer")
    if not roles:
        terms.extend(key_skills[:5])

    seen = set()
    unique = [t for t in terms if not (t in seen or seen.add(t))]
    return unique[:10]


def _known_code(location: str) -> str | None:
    """The countryCode for the places we know by name, else None.
    Whole words only: "Milwaukee" must not hit "uk", "Indiana" not "india"."""
    words = " ".join(re.findall(r"[a-z]+", location.lower()))
    loc = f" {words} "
    if any(f" {x} " in loc for x in ["ireland", "dublin"]):
        return "ie"
    if any(
        f" {x} " in loc
        for x in [
            "india",
            "bangalore",
            "bengaluru",
            "mumbai",
            "hyderabad",
            "delhi",
            "pune",
            "chennai",
        ]
    ):
        return "in"
    if any(
        f" {x} " in loc
        for x in ["uae", "united arab emirates", "dubai", "abu dhabi", "sharjah"]
    ):
        return "ae"
    if any(f" {x} " in loc for x in ["saudi arabia", "riyadh", "jeddah", "dammam"]):
        return "sa"
    if any(f" {x} " in loc for x in ["qatar", "doha"]):
        return "qa"
    if any(
        f" {x} " in loc
        for x in [
            "uk",
            "united kingdom",
            "england",
            "scotland",
            "london",
            "manchester",
            "birmingham",
            "edinburgh",
            "glasgow",
            "bristol",
        ]
    ):
        return "gb"
    if any(
        f" {x} " in loc
        for x in [
            "germany",
            "berlin",
            "munich",
            "hamburg",
            "frankfurt",
            "cologne",
            "deutschland",
        ]
    ):
        return "de"
    if any(f" {x} " in loc for x in ["netherlands", "amsterdam", "rotterdam"]):
        return "nl"
    if any(f" {x} " in loc for x in ["canada", "toronto", "vancouver", "montreal"]):
        return "ca"
    if any(f" {x} " in loc for x in ["australia", "sydney", "melbourne", "brisbane"]):
        return "au"
    if any(f" {x} " in loc for x in ["singapore"]):
        return "sg"
    if any(f" {x} " in loc for x in ["france", "paris"]):
        return "fr"
    if any(
        f" {x} " in loc for x in ["remote", "worldwide", "global", "anywhere", "europe"]
    ):
        return "us"  # Indeed's remote/global jobs indexed under US
    return None


def _detect_country_code(location: str) -> str:
    """Indeed's countryCode. Unknown places stay "us": the Indeed API is only trusted with the
    countries listed above. JSearch has its own, wider list (jsearch_crawler.country_code)."""
    return _known_code(location) or "us"


def _detect_location_string(location: str) -> str:
    """Clean up the location string for Indeed's location param."""
    loc = location.lower()
    if any(x in loc for x in ["remote", "worldwide", "global", "anywhere"]):
        return "Remote"
    if "europe" in loc:
        return "Europe"
    # pass through as-is - Indeed handles free text well
    return location


def _jobsapi_headers() -> dict:
    return {
        "X-RapidAPI-Key": settings.jobsapi_key,
        "X-RapidAPI-Host": "jobs-api14.p.rapidapi.com",
    }


def _skip_jobsapi(max_stored: int | None, label: str) -> dict | None:
    if not settings.jobsapi_key:
        print(f"[{label}] SKIPPED - JOBSAPI_KEY not set in server .env")
        return {
            "found": 0,
            "stored": 0,
            "skipped": 0,
            "errors": [{"source": "indeed", "kind": "missing_key"}],
        }
    if max_stored is not None and max_stored <= 0:
        print(f"[{label}] SKIPPED - storage cap already reached this cycle")
        return {"found": 0, "stored": 0, "skipped": 0, "errors": []}
    return None


async def crawl_jobs_for_user_jobsapi(
    user: dict,
    max_stored: int | None = None,
    cache_max_age: int = search_cache.AUTO_MAX_AGE,
) -> dict:
    skipped_early = _skip_jobsapi(max_stored, "jobsapi-indeed")
    if skipped_early:
        return skipped_early

    db = get_database()

    # always fetch fresh preferences
    fresh_user = await db.users.find_one({"_id": ObjectId(user["_id"])})
    if fresh_user:
        user = fresh_user

    search_terms = _build_search_terms(user)
    locations = search_locations(user)

    headers = _jobsapi_headers()

    found = 0
    stored = 0
    skipped = 0
    errors: list[dict] = []
    dead = False  # quota / rate limit / auth: stop calling this source
    extras = search_plan.ExtraBudget()  # real calls beyond the primary role this run

    def _at_cap() -> bool:
        return dead or (max_stored is not None and stored >= max_stored)

    async with httpx.AsyncClient(timeout=15) as client:
        for term in search_terms:
            if _at_cap():
                break
            for raw_location in locations:
                if _at_cap():
                    break
                country_code = _detect_country_code(raw_location)
                location_str = _detect_location_string(raw_location)

                async def _fetch(
                    term=term, location_str=location_str, country_code=country_code
                ):
                    # Only a real call is counted: a cached answer never gets here.
                    if search_plan.is_extra(term, search_terms):
                        extras.take()
                    await asyncio.sleep(1.5)
                    resp = await client.get(
                        f"{BASE_URL}/v2/indeed/search",
                        headers=headers,
                        params={
                            "query": term,
                            "location": location_str,
                            "countryCode": country_code,
                            "sortType": "relevance",
                            "radius": "30",
                            "radiusType": "km",
                        },
                    )
                    resp.raise_for_status()
                    return resp.json()

                try:
                    data = await search_cache.cached_fetch(
                        "indeed",
                        (term, location_str, country_code),
                        _fetch,
                        cache_max_age,
                    )
                except search_plan.ExtraCallsUsed:
                    continue  # cached pairs after this one are still free
                except httpx.HTTPStatusError as e:
                    body = e.response.text[:200] if e.response is not None else ""
                    print(
                        f"[jobsapi-indeed] HTTP {e.response.status_code} for "
                        f"'{term}' @ '{raw_location}' ({country_code}): {body}"
                    )
                    kind = se.classify_exception(e)
                    se.add_error(errors, "indeed", kind)
                    dead = kind in se.STOP_KINDS
                    if dead:
                        break
                    continue
                except Exception as e:
                    print(
                        f"[jobsapi-indeed] Error for '{term}' @ '{raw_location}' ({country_code}): {e}"
                    )
                    se.add_error(errors, "indeed", se.NETWORK)
                    continue

                jobs = data.get("data", [])
                print(
                    f"[jobsapi-indeed] '{term}' @ '{raw_location}' → {len(jobs)} results"
                )

                for job in jobs:
                    if _at_cap():
                        break
                    found += 1
                    url = job.get("applyUrl", "")
                    if not url:
                        skipped += 1
                        continue

                    title = job.get("title", "Unknown Role")
                    company_obj = job.get("company", {}) or {}
                    company = company_obj.get("name", "")
                    location_obj = job.get("location", {}) or {}
                    job_location = location_obj.get("location", raw_location)
                    user_id = str(user["_id"])

                    full_text = job.get("description", "")
                    if is_incomplete_jd(full_text):
                        skipped += 1
                        continue

                    existing = await find_duplicate_job(
                        db,
                        user_id=user_id,
                        url=url,
                        title=title,
                        company=company,
                        location=job_location,
                    )
                    if existing:
                        old_text = existing.get("full_text", "")
                        if len(full_text) > len(old_text) + 100 and is_incomplete_jd(
                            old_text
                        ):
                            await db.jobs.update_one(
                                {"_id": existing["_id"]},
                                {
                                    "$set": {
                                        "full_text": full_text,
                                        "snippet": full_text[:400],
                                        "source": "jobsapi-indeed",
                                        "url": url,
                                        "url_hash": hash_url(url),
                                        "company": company_obj.get("name", ""),
                                        "location": location_obj.get(
                                            "location", raw_location
                                        ),
                                    },
                                    "$unset": {f"ratings.{user_id}": ""},
                                },
                            )
                            stored += 1
                            print(
                                f"[jobsapi-indeed] Upgraded thin JD: {title} @ {company}"
                            )
                        else:
                            skipped += 1
                        continue

                    url_hash = hash_url(url)

                    # Relevance filter - avoid storing clearly off-target jobs
                    if not _is_relevant_job(full_text, user):
                        skipped += 1
                        continue

                    # JobsAPI sometimes includes postedDate
                    posted_at = None
                    posted = (
                        job.get("postedDate") or job.get("date") or job.get("posted")
                    )
                    if posted:
                        try:
                            posted_dt = datetime.fromisoformat(
                                str(posted).replace("Z", "+00:00")
                            )
                            if posted_dt < datetime.now(timezone.utc) - timedelta(
                                days=settings.max_job_age_days
                            ):
                                skipped += 1
                                continue
                            posted_at = posted_dt.isoformat()
                        except Exception:
                            posted_at = None

                    doc = {
                        "title": title,
                        "url": url,
                        "url_hash": url_hash,
                        "content_fingerprint": content_fingerprint(
                            title, company, job_location
                        ),
                        "snippet": full_text[:400],
                        "full_text": full_text,
                        "company": company_obj.get("name", ""),
                        "location": location_obj.get("location", raw_location),
                        "source": "jobsapi-indeed",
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
                        f"[jobsapi-indeed] Stored: {doc['title']} @ {doc['company']} ({raw_location})"
                    )

    return {"found": found, "stored": stored, "skipped": skipped, "errors": errors}


def _is_relevant_job(full_text: str, user: dict) -> bool:
    """Lightweight relevance gate before persisting job."""
    text = full_text.lower()

    key_skills = user.get("key_skills", [])
    if not key_skills:
        cv = user.get("cv", {})
        structured = cv.get("structured", {})
        all_skills = flatten_skills(structured.get("skills", []))
        skip = {"HTML5", "CSS3", "Git / GitHub", "Postman", "Agile / Scrum"}
        key_skills = [s for s in all_skills if s not in skip][:5]

    if key_skills:
        matches = sum(1 for sk in key_skills if _mentions(sk, text))
        primary = user.get("primary_role", "").lower()
        if matches == 0 and primary and not _mentions(primary.split()[0], text):
            return False

    return True
