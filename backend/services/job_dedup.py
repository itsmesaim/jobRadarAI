"""Shared job deduplication helpers - per-user URL and content fingerprints."""

from __future__ import annotations

import asyncio
import hashlib
import re
from collections import defaultdict
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

from services.places import in_english

_TRACKING_PARAMS = frozenset(
    {
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "utm_term",
        "utm_content",
        "utm_id",
        "gclid",
        "fbclid",
        "mc_cid",
        "mc_eid",
        "ref",
        "source",
        "src",
        "trk",
        "tracking",
        "campaign",
        "affiliate",
        "clickid",
    }
)


def normalize_url(url: str) -> str:
    """Canonicalize a job URL so tracking params and trivial variants share one hash."""
    url = (url or "").strip()
    if not url:
        return ""

    parsed = urlparse(url.lower())
    if not parsed.scheme or not parsed.netloc:
        return url.lower().rstrip("/")

    query = parse_qs(parsed.query, keep_blank_values=False)
    filtered = {
        k: v
        for k, v in query.items()
        if k.lower() not in _TRACKING_PARAMS and not k.lower().startswith("utm_")
    }
    clean_query = urlencode(sorted(filtered.items()), doseq=True)

    path = parsed.path.rstrip("/") or "/"
    return urlunparse((parsed.scheme, parsed.netloc, path, "", clean_query, ""))


def hash_url(url: str) -> str:
    normalized = normalize_url(url)
    if not normalized:
        return hashlib.sha256(b"").hexdigest()
    return hashlib.sha256(normalized.encode()).hexdigest()


def _normalize_text(value: str) -> str:
    value = (value or "").lower()
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


# Legal-form words boards add or drop for the same employer ("Acme GmbH" on
# Jooble, "Acme" on Indeed). Only stripped from the END of the name.
_COMPANY_SUFFIXES = frozenset(
    "gmbh ag se kg ug mbh ohg co inc incorporated ltd limited llc llp plc corp "
    "corporation company bv nv sa sas sarl srl spa ab as oy pty".split()
)


def _company_key(company: str) -> str:
    words = _normalize_text(company).split()
    while len(words) > 1 and words[-1] in _COMPANY_SUFFIXES:
        words.pop()
    return " ".join(words)


def _location_key(location: str) -> str:
    # "Berlin, Germany" (Jooble) vs "Berlin" (Indeed): compare the city only.
    return _normalize_text(in_english(location or "").split(",")[0])


def _hash_parts(*parts: str) -> str:
    return hashlib.sha256("|".join(p for p in parts if p).encode()).hexdigest()


def content_fingerprint(title: str, company: str, location: str = "") -> str:
    """Stable per-listing fingerprint when boards use different apply URLs."""
    return _hash_parts(
        _normalize_text(title), _company_key(company), _location_key(location)
    )


def _legacy_fingerprint(title: str, company: str, location: str = "") -> str:
    """Pre-2026-12-08 fingerprint (exact company/location). Jobs already stored
    carry it, so lookups check both or every old job is duplicated once.
    ponytail: drop once old jobs have aged out of the db."""
    return _hash_parts(
        _normalize_text(title), _normalize_text(company), _normalize_text(location)
    )


async def find_duplicate_job(
    db,
    *,
    user_id: str,
    url: str,
    title: str = "",
    company: str = "",
    location: str = "",
) -> dict | None:
    """Return the existing job doc if this user already has an equivalent listing."""
    url_hash = hash_url(url)
    existing = await db.jobs.find_one({"crawled_by": user_id, "url_hash": url_hash})
    if existing:
        return existing

    if not _normalize_text(title) and not _normalize_text(company):
        return None

    fps = list(
        {
            content_fingerprint(title, company, location),
            _legacy_fingerprint(title, company, location),
        }
    )
    return await db.jobs.find_one(
        {"crawled_by": user_id, "content_fingerprint": {"$in": fps}},
    )


async def job_exists_for_user(
    db,
    *,
    user_id: str,
    url: str,
    title: str = "",
    company: str = "",
    location: str = "",
) -> bool:
    """Return True if this user already has an equivalent job stored."""
    return (
        await find_duplicate_job(
            db,
            user_id=user_id,
            url=url,
            title=title,
            company=company,
            location=location,
        )
    ) is not None


# /crawl runs the scrapers concurrently (asyncio.gather), so check-then-insert
# must not interleave for one user.
# ponytail: in-process lock, fine for the single PM2 API process; with several
# workers, add a unique index on (crawled_by, content_fingerprint) instead.
_user_locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)


async def insert_job_if_new(db, doc: dict) -> bool:
    """Insert a scraped job unless this user already has it. Returns True if stored.
    Never raises on a duplicate (a racing insert hits the unique url_hash index)."""
    from pymongo.errors import DuplicateKeyError

    from services.job_age import parse_closing_date

    user_id = doc["crawled_by"]
    if "closes_at" not in doc:
        closes = parse_closing_date(
            f"{doc.get('full_text') or ''}\n{doc.get('snippet') or ''}"
        )
        if closes:
            doc["closes_at"] = closes
    # Match on the exact hashes this doc will store, so two racing scrapers
    # see each other. Old-fingerprint matches are the caller's pre-check.
    same = [{"url_hash": doc["url_hash"]}]
    if _normalize_text(doc.get("title", "")) or _normalize_text(doc.get("company", "")):
        same.append({"content_fingerprint": doc.get("content_fingerprint")})
    async with _user_locks[user_id]:
        if await db.jobs.find_one({"crawled_by": user_id, "$or": same}, {"_id": 1}):
            return False
        try:
            await db.jobs.insert_one(doc)
        except DuplicateKeyError:
            return False
        return True
