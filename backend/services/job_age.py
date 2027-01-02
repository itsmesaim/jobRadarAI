"""One place to decide how old a job is, and whether it is too old to bother with.

Boards (Jooble especially) give an index-refresh date, not the real posting date,
so when posted_at is missing we look for "posted 5 weeks ago" style text in the JD.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

from config import settings

_UNIT_DAYS = {"day": 1, "week": 7, "month": 30, "year": 365}
_REL = re.compile(
    r"\b(?:posted|published|listed|added)?\s*(\d{1,3})\+?\s*(day|week|month|year)s?\s+ago\b",
    re.I,
)
_A_UNIT = re.compile(r"\b(?:posted\s+)?an?\s+(week|month|year)\s+ago\b", re.I)


def parse_dt(v) -> datetime | None:
    if isinstance(v, str):
        try:
            v = datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(v, datetime):
        return None
    return v if v.tzinfo else v.replace(tzinfo=timezone.utc)


def effective_dt(job: dict) -> datetime:
    """Best guess of when this job went live; used for sorting."""
    return (
        parse_dt(job.get("posted_at"))
        or parse_dt(job.get("crawled_at"))
        or datetime.min.replace(tzinfo=timezone.utc)
    )


# Company history, not the posting date: "founded 12 years ago", "launched 3 years ago".
_HISTORY = re.compile(
    r"(?:founded|established|launched|started|started up|created|formed|began|since|joined|"
    r"opened|acquired|merged)[ \t,]+(?:\w+[ \t,]+){0,3}$",
    re.I,
)


def _is_history(text: str, start: int) -> bool:
    return bool(_HISTORY.search(text[max(0, start - 40) : start]))


def text_age_days(text: str) -> int | None:
    """Largest 'N days/weeks/months ago' found in the text (first 4000 chars),
    ignoring company-history mentions like 'founded 12 years ago'."""
    text = (text or "")[:4000]
    ages = [
        int(m[1]) * _UNIT_DAYS[m[2].lower()]
        for m in _REL.finditer(text)
        if not _is_history(text, m.start(1))
    ]
    ages += [
        _UNIT_DAYS[m[1].lower()]
        for m in _A_UNIT.finditer(text)
        if not _is_history(text, m.start())
    ]
    return max(ages) if ages else None


def job_age_days(job: dict) -> int | None:
    """Days since posting, or None when we genuinely can't tell."""
    posted = parse_dt(job.get("posted_at"))
    if posted:
        return (datetime.now(timezone.utc) - posted).days
    return text_age_days(f"{job.get('snippet') or ''}\n{job.get('full_text') or ''}")


# ── ageing: Old tag, Old jobs view, follow-up prompts ───────────────────────
# Age counts from the posted date, else the date we added the job. Never from guesses in
# the description text (that is is_stale's job). Nothing here deletes a job.
DEFAULT_TAG_DAYS = 10  # untouched job gets an "Old" tag
DEFAULT_OLD_DAYS = 30  # untouched job moves to the Old jobs view
DEFAULT_FOLLOWUP_DAYS = 14  # applied / interviewing / follow up with no status change
WAITING_STATUSES = ("APPLIED", "INTERVIEWING", "FOLLOWUP")
SAVED_STATUSES = ("SAVED", "HALF_APPLIED")  # keep the shorter, older nudge


def age_prefs(user: dict | None) -> dict:
    """The user's thresholds in days: tag, old, followup (waiting), saved (saved/half applied)."""
    u = user or {}

    def pick(key: str, default: int) -> int:
        v = u.get(key)
        return (
            v
            if isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 365
            else default
        )

    return {
        "tag": pick("job_tag_days", DEFAULT_TAG_DAYS),
        "old": pick("job_old_days", DEFAULT_OLD_DAYS),
        "followup": pick("followup_days", DEFAULT_FOLLOWUP_DAYS),
        "saved": pick("saved_followup_days", settings.stale_followup_days),
    }


def listing_age(job: dict, now: datetime | None = None) -> tuple[int, str]:
    """(days, "posted" | "added"): from posted_at if it parses, else from crawled_at."""
    now = now or datetime.now(timezone.utc)
    posted = parse_dt(job.get("posted_at"))
    added = parse_dt(job.get("crawled_at"))
    start, basis = (posted, "posted") if posted else (added, "added")
    if not start:
        return 0, "added"
    return max(0, (now - start).days), basis


def is_engaged(job: dict, user_id: str) -> bool:
    """The user did something with this job: moved it past NEW, chatted about it, or built a pack."""
    if job.get(f"status_{user_id}") not in (None, "NEW"):
        return True
    if (job.get("job_threads") or {}).get(user_id):
        return True
    return bool((job.get("apply_pack_cache") or {}).get(user_id))


def engaged_clause(user_id: str) -> dict:
    """is_engaged as a Mongo query."""
    return {
        "$or": [
            {f"status_{user_id}": {"$exists": True, "$nin": ["NEW", None]}},
            {f"job_threads.{user_id}.0": {"$exists": True}},
            {f"apply_pack_cache.{user_id}": {"$exists": True}},
        ]
    }


def cleanup_keeps(user_id: str, rejected_can_go: bool = False) -> list[dict]:
    """Mongo clauses for jobs no cleanup may delete (use as $nor): applied, saved or ever
    moved on the board, chatted about, with a pack, or hidden with "Not for me" (deleting a
    hidden job would lose Undo and let a search add it again). `rejected_can_go` is for the one
    cleanup where the user picks their Rejected jobs."""
    clauses = engaged_clause(user_id)["$or"] + [{f"hidden_{user_id}": True}]
    if rejected_can_go:
        clauses[0] = {
            f"status_{user_id}": {"$exists": True, "$nin": ["NEW", None, "REJECTED"]}
        }
        return clauses
    # Moved and moved back to New: the move date stays.
    return clauses + [{f"status_at_{user_id}": {"$exists": True}}]


def age_bucket(
    job: dict, user_id: str, *, prefs: dict, now: datetime | None = None
) -> str:
    """ "fresh" | "aging" (Old tag) | "old" (Old jobs view). Touched jobs are always fresh."""
    if is_engaged(job, user_id):
        return "fresh"
    days, _ = listing_age(job, now)
    if days >= prefs["old"]:
        return "old"
    return "aging" if days >= prefs["tag"] else "fresh"


def needs_followup(
    job: dict, user_id: str, *, prefs: dict, now: datetime | None = None
) -> bool:
    """No status change for long enough: 14 days (editable) when waiting on a reply,
    7 for saved / half applied. A status change resets the clock."""
    status = job.get(f"status_{user_id}")
    if status in WAITING_STATUSES:
        limit = prefs["followup"]
    elif status in SAVED_STATUSES:
        limit = prefs["saved"]
    else:
        return False
    since = parse_dt(job.get(f"status_at_{user_id}")) or parse_dt(job.get("crawled_at"))
    if not since:
        return False
    return ((now or datetime.now(timezone.utc)) - since).days >= limit


def is_stale(job: dict) -> bool:
    age = job_age_days(job)
    return age is not None and age > settings.max_job_age_days


# ── closing dates ───────────────────────────────────────────────────────────
# A date only counts when it follows a closing cue; "15 Dec 2026" alone could
# be anything (a start date, a funding round).
_CUE = r"(?:closing\s+date|apply\s+by|application\s+deadline|deadline|applications?\s+close(?:s)?(?:\s+on)?)"
_MONTHS = {
    m: i
    for i, m in enumerate(
        [
            "jan",
            "feb",
            "mar",
            "apr",
            "may",
            "jun",
            "jul",
            "aug",
            "sep",
            "oct",
            "nov",
            "dec",
        ],
        1,
    )
}
_DATE_AFTER_CUE = re.compile(
    _CUE + r"\s*[:\-–]?\s*(?:is\s+)?"
    r"(?:(?P<d1>\d{1,2})(?:st|nd|rd|th)?\s+(?P<m1>[a-z]{3,9})\.?,?\s+(?P<y1>\d{4})"  # 15 Dec 2026
    r"|(?P<m2>[a-z]{3,9})\.?\s+(?P<d2>\d{1,2})(?:st|nd|rd|th)?,?\s+(?P<y2>\d{4})"  # December 20, 2026
    r"|(?P<y3>\d{4})-(?P<m3>\d{1,2})-(?P<d3>\d{1,2})"  # 2026-12-20
    r"|(?P<d4>\d{1,2})(?P<sep>[/.])(?P<m4>\d{1,2})[/.](?P<y4>\d{4}))",  # 20/12/2026
    re.I,
)
_VALID_THROUGH = re.compile(r'"validThrough"\s*:\s*"([^"]+)"')


def _month(name: str) -> int | None:
    return _MONTHS.get(name[:3].lower())


def parse_closing_date(text: str, location: str = "") -> datetime | None:
    """Closing date from JD text: JSON-LD validThrough, else a date right after
    "Closing date / Apply by / Deadline / Applications close". Day-first for
    numeric dates, month-first when the job is surely in the US. End of that day, UTC.
    None if not found."""
    from services.markets import surely_in_the_us

    text = (text or "")[:6000]
    m = _VALID_THROUGH.search(text)
    if m:
        return parse_dt(m.group(1))
    m = _DATE_AFTER_CUE.search(text)
    if not m:
        return None
    g = m.groupdict()
    try:
        if g["d1"]:
            y, mo, d = int(g["y1"]), _month(g["m1"]), int(g["d1"])
        elif g["d2"]:
            y, mo, d = int(g["y2"]), _month(g["m2"]), int(g["d2"])
        elif g["y3"]:
            y, mo, d = int(g["y3"]), int(g["m3"]), int(g["d3"])
        else:
            y, mo, d = int(g["y4"]), int(g["m4"]), int(g["d4"])
            if g["sep"] == "/" and d <= 12 and surely_in_the_us(location):
                mo, d = d, mo
        return datetime(y, mo, d, 23, 59, 59, tzinfo=timezone.utc) if mo else None
    except ValueError:  # 31 Feb and friends
        return None


def is_open(job: dict, user_id: str, now: datetime | None = None) -> bool:
    """Worth pushing to this user: not marked closed by their liveness check,
    closing date not passed, not a stale listing."""
    now = now or datetime.now(timezone.utc)
    if job.get(f"closed_{user_id}_at"):
        return False
    closes = parse_dt(job.get("closes_at"))
    if closes and closes < now and not job.get(f"reopened_{user_id}_at"):
        return False
    return not is_stale(job)


def open_fields(user_id: str) -> dict:
    """Mongo projection holding every field is_open reads. Use it whenever docs are
    fetched with a projection and then filtered with is_open."""
    return {
        "posted_at": 1,
        "snippet": 1,
        "full_text": 1,
        "closes_at": 1,
        f"closed_{user_id}_at": 1,
        f"reopened_{user_id}_at": 1,
    }


def open_job_query(user_id: str, now: datetime | None = None) -> dict:
    """Mongo half of is_open (closed flag + closing date). Staleness is
    text-based, so lists that need it filter with is_open in Python."""
    now = now or datetime.now(timezone.utc)
    return {
        f"closed_{user_id}_at": {"$exists": False},
        "$or": [
            {"closes_at": {"$exists": False}},
            {"closes_at": None},
            {"closes_at": {"$gte": now}},
            {f"reopened_{user_id}_at": {"$exists": True}},  # user said "still open"
        ],
    }


# ── liveness check (before Build CV) ────────────────────────────────────────
# Expired postings on most boards redirect (200 OK) to a generic page instead
# of 404ing, so the page text is checked for these phrases too.
DEAD_LISTING_MARKERS = (
    "no longer available",
    "no longer accepting applications",
    "position has been filled",
    "job has expired",
    "posting has expired",
    "vacancy is closed",
    "vacancy has closed",
    "job not found",
    "page not found",
    "this job is closed",
    "this position is closed",
)


_HIDDEN_OPEN = re.compile(r"<(script|style|noscript|template)\b|<!--", re.I)
_HIDDEN_CLOSE = {
    tag: re.compile(rf"</{tag}\s{{0,20}}>", re.I)
    for tag in ("script", "style", "noscript", "template")
} | {None: re.compile("-->")}
# "<" is excluded so a page of "<<<<" is read once, not once per "<".
_TAGS = re.compile(r"<[^<>]+>")


def _visible_text(html: str) -> str:
    """Page text a person would read: no scripts, styles or comments, no tags.
    One pass: a block that is never closed stays, and is not searched for again."""
    out, done, at, unclosed = [], 0, 0, set()
    while found := _HIDDEN_OPEN.search(html, at):
        tag = found[1].lower() if found[1] else None
        end = None if tag in unclosed else _HIDDEN_CLOSE[tag].search(html, found.end())
        if end is None:
            unclosed.add(tag)
            at = found.start() + 1
            continue
        out.append(html[done : found.start()])
        done = at = end.end()
    out.append(html[done:])
    return _TAGS.sub(" ", " ".join(out))


async def check_listing(url: str, *, client=None) -> str:
    """ "closed" (404/410 or a dead-listing phrase), "open", or "unknown"
    (bad/internal URL, network error, bot block, server error). Plain HTTP
    through the SSRF-safe fetch; no paid search."""
    import httpx
    from fastapi import HTTPException

    from services.url_fetch import get_page

    if not (url or "").strip():
        return "unknown"
    own = client is None
    client = client or httpx.AsyncClient(timeout=10.0)
    try:
        # 4 bytes a character at most: the 200k characters checked below all arrive.
        status, html = await get_page(
            client,
            url,
            800_000,
            headers={
                "User-Agent": f"{settings.app_name.replace(' ', '')}/1.0 (+listing-check)"
            },
        )
    except (HTTPException, httpx.HTTPError):
        return "unknown"
    finally:
        if own:
            await client.aclose()
    if status in (404, 410):
        return "closed"
    if status != 200:
        return "unknown"
    page = _visible_text(html[:200_000]).lower()
    return "closed" if any(m in page for m in DEAD_LISTING_MARKERS) else "open"


assert text_age_days("Posted 5 weeks ago") == 35 and text_age_days("a month ago") == 30
assert text_age_days("3 days ago") == 3 and text_age_days("no date here") is None
