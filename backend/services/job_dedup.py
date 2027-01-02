"""Shared job deduplication helpers - per-user URL and content fingerprints."""

from __future__ import annotations

import asyncio
import hashlib
import re
import unicodedata
from collections import defaultdict
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from services.countries import ISO_CODES, canonical_country, code_in_text
from services.markets import _US_CODES, _US_STATES, _written_countries
from services.places import in_english
from services.work_rights import _COUNTRY_WORDS, has_word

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
        "trk",
        "tracking",
        "campaign",
        "affiliate",
        "clickid",
        "gh_src",
        "lever-source",
        "lever-origin",
    }
)
# Some sites keep the job's number here ("?ref=1001"), others where the click came from.
_MAYBE_TRACKING = frozenset({"ref", "source", "src"})
# Company boards: the form page of a job, and the second address of the same board.
_FORM_PAGE = re.compile(r"/(?:apply|application)$", re.I)
_FORM_HOSTS = ("lever.co", "ashbyhq.com")
_SAME_HOST = {"job-boards.greenhouse.io": "boards.greenhouse.io"}


def _names_a_job(fragment: str) -> bool:
    """ "#/job/1" and "#job-1" are pages of their own. "#apply" is a place on the page, and
    ":~:" marks text to highlight."""
    return not fragment.startswith(":~:") and bool(re.search(r"[/\d]", fragment))


def normalize_url(url: str, *, before_2027: bool = False) -> str:
    """Canonicalize a job URL so tracking params and trivial variants share one hash.
    `before_2027`: the older rule, which lowercased ids and dropped every ref, source and
    fragment. Only used to find jobs stored then."""
    url = (url or "").strip()
    if not url:
        return ""

    parsed = urlparse(url.lower() if before_2027 else url)
    if not parsed.scheme or not parsed.netloc:
        return url.lower().rstrip("/")

    def kept(key: str, value: str) -> bool:
        if key in _MAYBE_TRACKING:
            return not before_2027 and bool(re.search(r"\d", value))
        return key not in _TRACKING_PARAMS and not key.startswith("utm_")

    query = [(k.lower(), v) for k, v in parse_qsl(parsed.query)]
    # by name only: the order of a repeated name stays
    filtered = sorted((p for p in query if kept(*p)), key=lambda p: p[0])
    clean_query = urlencode(filtered)

    host = parsed.netloc.lower()
    host = _SAME_HOST.get(host, host)
    path = parsed.path.rstrip("/")
    if host.endswith(_FORM_HOSTS):
        path = _FORM_PAGE.sub("", path)
    fragment = "" if before_2027 else parsed.fragment
    fragment = fragment if _names_a_job(fragment) else ""
    return urlunparse((parsed.scheme, host, path or "/", "", clean_query, fragment))


def hash_url(url: str, *, before_2027: bool = False) -> str:
    normalized = normalize_url(url, before_2027=before_2027)
    if not normalized:
        return hashlib.sha256(b"").hexdigest()
    return hashlib.sha256(normalized.encode()).hexdigest()


def _normalize_text(value: str) -> str:
    """Words in lower case. Letters of every script stay, so do "C++" and "C#"; Latin
    accents go ("Z\u00fcrich" is "Zurich")."""
    value = unicodedata.normalize("NFKD", (value or "").lower())
    value = "".join(
        c if c in "+#" or unicodedata.category(c)[0] in "LNM" else " "
        for c in value
        if unicodedata.combining(c) not in (202, 220, 230)
    )
    # "+" and "#" only count at the end of a word that starts with a letter.
    value = re.sub(r"(?<![^\W\d_])[+#]+|[+#]+(?=\w)", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def _ascii_text(value: str) -> str:
    """How words were normalised before 2026-12-30: only used to find older jobs."""
    return re.sub(r"[^a-z0-9]+", " ", (value or "").lower()).strip()


# Legal-form words boards add or drop for the same employer ("Acme GmbH" on
# Jooble, "Acme" on Indeed). Only stripped from the END of the name.
_COMPANY_SUFFIXES = frozenset(
    "gmbh ag se kg ug mbh ohg co inc incorporated ltd limited llc llp plc corp "
    "corporation company bv nv sa sas sarl srl spa ab as oy pty".split()
)


def _company_key(company: str, words_of=_normalize_text) -> str:
    words = words_of(company).split()
    while len(words) > 1 and words[-1] in _COMPANY_SUFFIXES:
        words.pop()
    return " ".join(words)


def _location_key(location: str, words_of=_normalize_text) -> str:
    # "Berlin, Germany" (Jooble) vs "Berlin" (Indeed): compare the city only.
    return words_of(in_english(location or "").split(",")[0])


def _hash_parts(*parts: str) -> str:
    return hashlib.sha256("|".join(p for p in parts if p).encode()).hexdigest()


def content_fingerprint(title: str, company: str, location: str = "") -> str:
    """Stable per-listing fingerprint when boards use different apply URLs. Empty when the
    title or the employer is not known: then only the text can tell (see `same_job`)."""
    title, company = _normalize_text(title), _company_key(company)
    if not title or not company:
        return ""
    return _hash_parts(title, company, _location_key(location))


def _older_fingerprints(title: str, company: str, location: str) -> set[str]:
    """How stored jobs may be fingerprinted: the exact words (before 2026-12-08), ASCII
    letters only, and hand-added jobs without their city (both before 2026-12-30). These
    find candidates only; `same_job` decides.
    ponytail: drop once old jobs have aged out of the db."""
    a = _ascii_text
    return {
        _hash_parts(a(title), a(company), a(location)),
        _hash_parts(a(title), _company_key(company, a), _location_key(location, a)),
        _hash_parts(a(title), _company_key(company, a)),
    }


_TEXT_MIN, _TEXT_USED = (
    200,
    6000,
)  # boards cut long texts, so only the start is compared


def text_key(text: str) -> str:
    """One value for the same job text whatever its layout. Empty for a short text."""
    words = _normalize_text(text)
    return _hash_parts(words[:_TEXT_USED]) if len(words) >= _TEXT_MIN else ""


def _country_codes(location: str) -> set[str]:
    """The countries a place may be in, as ISO codes: "Berlin, DE" is Germany or Delaware."""
    text = in_english(location or "")
    if code := code_in_text(text):
        return {code}
    codes: set[str] = set()
    for part in (p.strip() for p in re.split(r"[,/|()\-]", text)):
        if country := canonical_country(part):
            codes.add(ISO_CODES.get(country, ""))
        if re.fullmatch(r"[A-Z]{2}", part):
            codes |= {part.lower()} & set(ISO_CODES.values())
            codes |= {"us"} if part in _US_CODES else set()
    if any(has_word(text, state) for state in _US_STATES):
        codes.add("us")
    written = _written_countries(text)
    if not codes and len(written) == 1:  # "London, ON" is not the London in the UK
        codes.add(ISO_CODES.get(canonical_country(min(written)) or "", ""))
    if not codes:
        for country, words in _COUNTRY_WORDS.items():
            if any(has_word(text, w) for w in words):
                codes.add(ISO_CODES.get(canonical_country(country) or "", ""))
    return codes - {""}


def _starts_with(a: list[str], b: list[str]) -> bool:
    short, long = sorted((a, b), key=len)
    return long[: len(short)] == short


def same_job(a: dict, b: dict) -> bool:
    """Are two listings one job? The title must match and the places must not disagree.
    Then the same employer and city settle it, or the same text with an employer and a
    city written in a longer and a shorter way ("sarvam" / "Sarvam AI", "Dublin 2").
    Anything less certain is two jobs: a copy on the list costs less than a lost job."""
    title = _normalize_text(a.get("title", ""))
    if not title or title != _normalize_text(b.get("title", "")):
        return False
    here, there = a.get("location") or "", b.get("location") or ""
    countries = _country_codes(here), _country_codes(there)
    if all(countries) and not countries[0] & countries[1]:
        return False
    employers = _company_key(a.get("company", "")), _company_key(b.get("company", ""))
    cities = _location_key(here), _location_key(there)
    if all(employers) and employers[0] == employers[1] and cities[0] == cities[1]:
        return True

    text = text_key(a.get("full_text") or "")
    if not text or text != text_key(b.get("full_text") or ""):
        return False
    if cities[0] != cities[1] and not (
        all(cities) and _starts_with(cities[0].split(), cities[1].split())
    ):
        return False
    return (
        not all(employers)
        or employers[0].replace(" ", "") == employers[1].replace(" ", "")
        or _starts_with(employers[0].split(), employers[1].split())
    )


async def find_duplicate_job(
    db,
    *,
    user_id: str,
    url: str,
    title: str = "",
    company: str = "",
    location: str = "",
    text: str = "",
) -> dict | None:
    """Return the existing job doc if this user already has an equivalent listing."""
    url_hash = hash_url(url)
    existing = await db.jobs.find_one({"crawled_by": user_id, "url_hash": url_hash})
    if existing:
        return existing
    # ponytail: drop once old jobs have aged out of the db
    older = await db.jobs.find_one(
        {"crawled_by": user_id, "url_hash": hash_url(url, before_2027=True)}
    )
    if older and normalize_url(older.get("url") or "") == normalize_url(url):
        return older
    if not _normalize_text(title):
        return None

    new = {"title": title, "company": company, "location": location, "full_text": text}
    prints = {content_fingerprint(title, company, location)} - {""}
    if _normalize_text(company):
        prints |= _older_fingerprints(title, company, location)
    either = [{"content_fingerprint": {"$in": list(prints)}}]
    if key := text_key(text):
        either.append({"text_key": key})
    async for job in db.jobs.find({"crawled_by": user_id, "$or": either}):
        # A record without its title can only be judged by its fingerprint.
        if not job.get("title") or same_job(new, job):
            return job
    return None


async def job_exists_for_user(db, **listing) -> bool:
    """Return True if this user already has an equivalent job stored."""
    return await find_duplicate_job(db, **listing) is not None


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
            f"{doc.get('full_text') or ''}\n{doc.get('snippet') or ''}",
            doc.get("location") or "",
        )
        if closes:
            doc["closes_at"] = closes
    doc["text_key"] = text_key(doc.get("full_text") or "")
    async with _user_locks[user_id]:
        if await job_exists_for_user(
            db,
            user_id=user_id,
            url=doc.get("url") or "",
            title=doc.get("title", ""),
            company=doc.get("company", ""),
            location=doc.get("location", ""),
            text=doc.get("full_text") or "",
        ):
            return False
        try:
            await db.jobs.insert_one(doc)
        except DuplicateKeyError:
            return False
        return True
