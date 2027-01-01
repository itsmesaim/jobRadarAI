"""Company ATS board crawler: Greenhouse / Lever / Ashby public job feeds.

Free, keyless board APIs. User supplies board URLs or `ats:slug` entries in
`ats_boards` (Settings). No Google scrape, no Apify.
# working pattern that doesn't need a browser.
"""

from __future__ import annotations

import asyncio
import json
import random
import html
import re
import zlib
from datetime import datetime, timezone

from config import settings
from pathlib import Path
from urllib.parse import urlparse

import httpx
from bson import ObjectId

from database import get_database
from services.job_dedup import (
    content_fingerprint,
    hash_url,
    insert_job_if_new,
    job_exists_for_user,
)
from services import search_cache
from services.cv_parser import flatten_skills
from services.jd_text import fit_jd
from services.job_age import age_prefs, listing_age
from services.jooble_crawler import _clean_html, _is_relevant_job, _mentions
from services.countries import country_from_source
from services.markets import location_ok as _location_ok, with_country

_MAX_PER_BOARD = 40
_USER_AGENT = (
    f"{settings.app_name.replace(' ', '')}/1.0 (+ats-boards; company career sync)"
)

_GH_HOSTS = (
    "boards.greenhouse.io",
    "job-boards.greenhouse.io",
    "boards-api.greenhouse.io",
)
_LEVER_HOSTS = ("jobs.lever.co", "api.lever.co", "api.eu.lever.co")
_ASHBY_HOSTS = ("jobs.ashbyhq.com", "api.ashbyhq.com")


_SLUG = re.compile(r"[\w-][\w.-]*")


def parse_ats_board(entry: str) -> tuple[str, str] | None:
    """(ats, slug) for a usable entry. The slug goes into an API URL, so it is checked."""
    board = _parse_entry(entry)
    return board if board and _SLUG.fullmatch(board[1]) else None


def _parse_entry(entry: str) -> tuple[str, str] | None:
    """Return (ats, slug) from a URL or `greenhouse:stripe` / bare slug guess."""
    raw = (entry or "").strip()
    if not raw:
        return None

    if ":" in raw and "://" not in raw:
        ats, _, slug = raw.partition(":")
        ats, slug = ats.strip().lower(), slug.strip().strip("/")
        if ats in ("greenhouse", "lever", "ashby") and slug:
            return ats, slug
        return None

    if "://" not in raw:
        # bare token: Greenhouse is the common default for tech boards
        slug = raw.strip("/")
        return ("greenhouse", slug) if slug else None

    try:
        parsed = urlparse(raw if "://" in raw else f"https://{raw}")
    except Exception:
        return None
    host = (parsed.netloc or "").lower().removeprefix("www.")
    parts = [p for p in (parsed.path or "").split("/") if p]

    if any(host.endswith(h) for h in _GH_HOSTS) or "greenhouse" in host:
        if parts:
            return "greenhouse", parts[0]
    if any(host.endswith(h) for h in _LEVER_HOSTS) or "lever.co" in host:
        if parts:
            return "lever", parts[0]
    if any(host.endswith(h) for h in _ASHBY_HOSTS) or "ashby" in host:
        if parts:
            # jobs.ashbyhq.com/{slug}/... or posting-api/job-board/{slug}
            if parts[0] == "posting-api" and len(parts) >= 3:
                return "ashby", parts[2]
            return "ashby", parts[0]
    return None


# Same job under different names; seniority words say nothing about the kind of job.
_ROLE_SWAPS = (
    (r"full[\s-]*stack", "fullstack"),
    (r"front[\s-]*end", "frontend"),
    (r"back[\s-]*end", "backend"),
    (r"software development engineer|\bsde\b", "software engineer"),
    (r"\b(?:developer|programmer|dev|swe)\b", "engineer"),
    (r"\bmern(?:[\s-]*stack)?\b|\bmean[\s-]*stack\b", "fullstack"),
    (r"\b(?:machine[\s-]*learning|gen(?:erative)?[\s-]*ai|llm|ml)\b", "ai"),
    (r"\bui(?:\s*/\s*ux)?(?=\s+engineer\b)", "frontend"),
)
_ROLE_NOISE = {
    "senior", "junior", "lead", "staff", "principal", "sr", "jr", "associate", "i", "ii",
    "iii", "iv", "the", "a", "an", "and", "of", "for", "in", "at", "remote",
    "snr", "mid", "graduate", "grad", "intern", "internship", "trainee", "apprentice",
    "entry", "level", "programme", "program", "registered",
}  # fmt: skip


def _role_words(text: str) -> set[str]:
    text = (text or "").lower()
    for pattern, word in _ROLE_SWAPS:
        text = re.sub(pattern, word, text)
    words = re.findall(r"[a-z0-9+#]+", text)
    return {w for w in words if w not in _ROLE_NOISE and not w.isdigit()}


def _target_roles(user: dict) -> list[str]:
    roles = [user.get("primary_role"), *(user.get("secondary_roles") or [])]
    return [r.strip() for r in roles if isinstance(r, str) and r.strip()]


# A developer title for someone else: selling, supporting, managing or advocating.
_NOT_BUILDING = {
    "sales", "business", "advocate", "advocacy", "evangelist", "solutions", "solution",
    "presales", "customer", "support", "success", "manager", "management", "marketing",
    "recruiter", "recruiting", "account", "partner", "relations", "director", "head",
}  # fmt: skip
# Where the job name ends and the team name starts.
_TEAM_SPLIT = re.compile(r"\s*(?:[,(\[|:]|\s[-\u2013\u2014]\s)\s*")
# Titles a full stack developer can fairly be shown.
_NEARBY = {
    "fullstack", "frontend", "backend", "web", "software", "application", "applications",
}  # fmt: skip
# MERN and MEAN name their parts, so a title naming one of them is the user's job too.
_MERN = re.compile(r"\bmern\b|\bmean[\s-]*stack\b", re.I)
_MERN_PARTS = ["React", "Node", "Node.js", "MongoDB"]
# A React developer is a frontend developer.
_FRONTEND_STACKS = {"react", "angular", "vue"}
# Another job even when the title holds the whole of the user's role ("Nurse Manager").
_ANOTHER_JOB = {"manager", "director", "head", "recruiter", "recruiting"}


def title_matches_role(user: dict, title: str) -> bool:
    """The job TITLE must be the user's target role or a close variant. Skills alone
    never pass: a sales job that "sells AWS tools" is not a developer job.

    A full stack target also takes frontend, backend, web and software titles, and any
    developer/engineer title that names one of the user's skills ("React Developer").
    Sales, solutions, support, advocate and manager titles never pass.

    With no target role saved, fall back to skills (title first, then nothing else
    to go on), and with no skills either keep everything."""
    words = _role_words(title)
    roles = _target_roles(user)
    skills = user.get("key_skills") or []
    if any(_MERN.search(r) for r in roles):
        skills = [*skills, *_MERN_PARTS]
    if roles:
        wanted = set().union(*(_role_words(r) for r in roles))
        # Only the job name counts: "Software Engineer, Customer Platform" is a developer
        # job on the customer platform team, "Sales Engineer - AWS" is a sales job.
        head = _role_words(_TEAM_SPLIT.split(title, maxsplit=1)[0])
        # Outside engineering the word before the job is a field, not another job:
        # "Business Data Analyst", "Management Accountant", "Sales and Marketing Executive".
        if not head & (_ANOTHER_JOB - wanted) and any(
            need and "engineer" not in need and need <= head
            for need in map(_role_words, roles)
        ):
            return True
        if head & (_NOT_BUILDING - wanted):
            return False
        for role in roles:
            need = _role_words(role)
            if need and need <= words:
                return True
            if "engineer" not in need or "engineer" not in words:
                continue
            # "Software Engineer" is every engineer role's plain form, with or without
            # a team name after it.
            if (head if "engineer" in head else words) <= {"software", "engineer"}:
                return True
            if need == {"software", "engineer"} and head & {"backend", "fullstack"}:
                return True
            if "fullstack" in need and words & _NEARBY:
                return True
            if need & _FRONTEND_STACKS and "frontend" in words:
                return True
            if any(_mentions(sk, title) for sk in skills):
                return True  # React Developer, for someone who lists React
        return False
    if not skills:
        return True
    return any(_mentions(sk, title) for sk in skills)


# Stacks that are not JavaScript, by the names a title or a skill list uses for them.
_OTHER_STACKS = (
    ("Java", "J2EE", "Java EE", "Spring Boot"),
    (".NET", "ASP.NET", "VB.NET", "DotNet", "C#"),
)
_JS_STACK = (
    "React", "ReactJS", "Node", "NodeJS", "MongoDB", "JavaScript", "TypeScript",
    "Next.js", "MERN",
)  # fmt: skip


def names_other_stack(user: dict, title: str, text: str) -> bool:
    """True for a Java or .NET title when the user searches for MERN or MEAN work and does
    not list that stack. A title that also names Node or React stays, and so does a full
    stack title when the job text names one of them."""
    roles = _target_roles(user)
    if not any(_MERN.search(r) for r in roles):
        return False
    skills = user.get("key_skills") or flatten_skills(
        ((user.get("cv") or {}).get("structured") or {}).get("skills") or []
    )
    own = " | ".join([*roles, *skills])
    named = [s for s in _OTHER_STACKS if any(_mentions(n, title) for n in s)]
    if not named or any(_mentions(n, own) for s in named for n in s):
        return False
    if any(_mentions(n, title) for n in _JS_STACK):
        return False
    full_stack = "fullstack" in _role_words(title)
    return not (full_stack and any(_mentions(n, text) for n in ("Node", "React")))


def board_job_ok(user: dict, title: str, location: str, text: str = "") -> bool:
    return (
        title_matches_role(user, title)  # cheapest, and most listings fail it
        and not names_other_stack(user, title, text)
        and _location_ok(user, location)
    )


def _posted_iso(raw) -> str | None:
    """A board's date (ISO text, or an epoch in seconds or milliseconds) as ISO, else None."""
    if not raw:
        return None
    try:
        if isinstance(raw, (int, float)):
            ts = float(raw)
            if ts > 1e12:  # Lever sends milliseconds
                ts /= 1000.0
            return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00")).isoformat()
    except Exception:
        return None


GLOBAL_BOARDS_FILE = (
    Path(__file__).resolve().parent.parent / "data" / "global_boards.json"
)


def global_boards() -> list[tuple[str, str]]:
    """The built-in boards, from data/global_boards.json. Empty when turned off or unreadable."""
    if not settings.global_boards_enabled:
        return []
    try:
        entries = json.loads(GLOBAL_BOARDS_FILE.read_text())
    except (OSError, ValueError):
        print("[ats] data/global_boards.json missing or unreadable", flush=True)
        return []
    boards = (parse_ats_board(str(e.get("board", ""))) for e in entries)
    return [b for b in boards if b]


def own_boards(user: dict) -> list[tuple[str, str]]:
    seen: set[tuple[str, str]] = set()
    out: list[tuple[str, str]] = []
    for entry in user.get("ats_boards") or []:
        parsed = parse_ats_board(str(entry))
        if not parsed or parsed in seen:
            continue
        seen.add(parsed)
        out.append(parsed)
    return out


def boards_for_user(user: dict) -> list[tuple[str, str]]:
    """The user's own boards first, then the built-in ones in a fresh order each run, so a
    per-run cap does not always favour the same companies."""
    own = own_boards(user)
    taken = set(own)
    shared = [b for b in global_boards() if b not in taken]
    random.shuffle(shared)
    return own + shared


# One board's listings are cached for everyone. Text is cut, and a large board is compressed,
# so one cache document stays below Mongo's 16 MB limit.
# ponytail: a count cap remains; split over several documents if a board ever passes it.
_CACHE_JOBS = 3000
_PACK_ABOVE = 300  # smaller boards are stored as they are


def _pack(jobs: list[dict]) -> bytes:
    return zlib.compress(json.dumps(jobs, default=str).encode(), 1)


async def _board_listings(client, ats: str, slug: str, max_age: int) -> list[dict]:
    async def fetch():
        jobs = (await _FETCHERS[ats](client, slug))[:_CACHE_JOBS]
        for j in jobs:
            j["full_text"] = fit_jd(j.get("full_text"))
        if len(jobs) <= _PACK_ABOVE:
            return jobs
        return await asyncio.to_thread(_pack, jobs)

    data = await search_cache.cached_fetch("ats", (ats, slug), fetch, max_age)
    if isinstance(data, bytes):
        data = await asyncio.to_thread(lambda: json.loads(zlib.decompress(data)))
    return data


_INLINE_TAG = re.compile(
    r"</?(?:a|b|i|u|em|strong|span|sup|sub|font|code)\b[^>]*>", re.I
)


def board_text(markup: str) -> str:
    """Plain text from a board's HTML, one line per paragraph or list item. A bare "<"
    that is not a tag ("teams of < 10") stays."""
    text = re.sub(r"\s+", " ", markup or "")  # the source's own breaks mean nothing
    text = re.sub(r"<li\b[^>]*>\s*", "\n- ", text, flags=re.I)
    text = re.sub(r"<br\b[^>]*>|</(?:ul|ol)>", "\n", text, flags=re.I)
    text = re.sub(r"</(?:p|div|h[1-6]|tr|section)>", "\n\n", text, flags=re.I)
    text = re.sub(r"<(?:p|div|h[1-6]|ul|ol)\b[^>]*>", "\n", text, flags=re.I)
    text = _INLINE_TAG.sub("", text)
    text = re.sub(r"</?[a-zA-Z!][^<>]*>", " ", text)
    return _tidy(html.unescape(text))


def _tidy(text: str) -> str:
    """Spaces collapsed inside each line, never more than one empty line."""
    lines = (re.sub(r"[^\S\n]+", " ", line).strip() for line in text.splitlines())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _lever_text(posting: dict) -> str:
    """The intro, every list (requirements, duties) and the closing text."""
    parts = [
        posting.get("descriptionPlain") or board_text(posting.get("description") or "")
    ]
    for block in posting.get("lists") or []:
        heading = board_text(block.get("text") or "")
        body = board_text(block.get("content") or "")
        parts.append("\n".join(p for p in (heading, body) if p))
    for key in ("additional", "salaryDescription"):
        parts.append(posting.get(f"{key}Plain") or board_text(posting.get(key) or ""))
    return _tidy("\n\n".join(p for p in parts if p))


def _places(first: str, others: list | None, remote: bool) -> list[str]:
    """Every location a posting lists, the main one first."""
    names = list(dict.fromkeys(p for p in [first, *(others or [])] if p)) or [""]
    if remote:
        names = [f"{p} (Remote)" if p else "Remote" for p in names]
    return names


async def _fetch_greenhouse(client: httpx.AsyncClient, slug: str) -> list[dict]:
    url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true"
    resp = await client.get(url)
    if resp.status_code == 404:
        return []
    resp.raise_for_status()
    jobs = []
    for j in resp.json().get("jobs") or []:
        loc = j.get("location") or {}
        loc_name = loc.get("name") if isinstance(loc, dict) else str(loc or "")
        # Greenhouse sends the HTML escaped, so it is decoded once before reading it.
        text = board_text(html.unescape(j.get("content") or ""))
        jobs.append(
            {
                "title": j.get("title") or "Unknown Role",
                "url": j.get("absolute_url") or "",
                "company": j.get("company_name") or slug,
                "location": loc_name,
                "full_text": text,
                "snippet": text[:400],
                # updated_at is when a recruiter last edited the posting (a median 53 days after it
                # went live on one real board), so it is never used as the posting date.
                "posted_at": j.get("first_published"),
                "source": "greenhouse",
                "query": f"greenhouse:{slug}",
            }
        )
    return jobs


async def _fetch_lever(client: httpx.AsyncClient, slug: str) -> list[dict]:
    jobs: list[dict] = []
    for base in (
        f"https://api.lever.co/v0/postings/{slug}?mode=json",
        f"https://api.eu.lever.co/v0/postings/{slug}?mode=json",
    ):
        resp = await client.get(base)
        if resp.status_code == 404:
            continue
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, list):
            continue
        for j in data:
            cats = j.get("categories") or {}
            country = country_from_source(j.get("country"))
            main = cats.get("location") or ""
            # The country is the main location's; the others come without one.
            places = _places(
                with_country(main, country) or country,
                [p for p in cats.get("allLocations") or [] if p != main],
                (j.get("workplaceType") or "").lower() == "remote",
            )
            text = _lever_text(j)
            jobs.append(
                {
                    "title": j.get("text") or "Unknown Role",
                    "url": j.get("hostedUrl") or j.get("applyUrl") or "",
                    "company": slug,
                    "location": places[0],
                    "locations": places,
                    "full_text": text,
                    "snippet": text[:400],
                    "posted_at": j.get("createdAt"),
                    "source": "lever",
                    "query": f"lever:{slug}",
                }
            )
        if jobs:
            break
    return jobs


def _ashby_place(location: str | None, address: dict | None) -> str:
    country = country_from_source((address or {}).get("addressCountry"))
    return with_country(location or "", country)


async def _fetch_ashby(client: httpx.AsyncClient, slug: str) -> list[dict]:
    url = f"https://api.ashbyhq.com/posting-api/job-board/{slug}"
    resp = await client.get(url)
    if resp.status_code == 404:
        return []
    resp.raise_for_status()
    jobs = []
    for j in resp.json().get("jobs") or []:
        if j.get("isListed") is False:
            continue
        text = j.get("descriptionPlain") or _clean_html(j.get("descriptionHtml") or "")
        # isRemote is true for hybrid jobs too, so it only counts when workplaceType is missing.
        workplace = (j.get("workplaceType") or "").lower()
        address = (j.get("address") or {}).get("postalAddress") or {}
        places = _places(
            _ashby_place(j.get("location"), address),
            [
                _ashby_place(s.get("location"), s.get("address"))
                for s in j.get("secondaryLocations") or []
                if isinstance(s, dict)
            ],
            workplace == "remote" if workplace else bool(j.get("isRemote")),
        )
        jobs.append(
            {
                "title": j.get("title") or "Unknown Role",
                "url": j.get("jobUrl") or j.get("applyUrl") or "",
                "company": slug,
                "location": places[0],
                "locations": places,
                "full_text": text,
                "snippet": text[:400],
                "posted_at": j.get("publishedAt"),
                "source": "ashby",
                "query": f"ashby:{slug}",
            }
        )
    return jobs


_FETCHERS = {
    "greenhouse": _fetch_greenhouse,
    "lever": _fetch_lever,
    "ashby": _fetch_ashby,
}


async def check_board(entry: str) -> tuple[bool, int, str]:
    """(ok, openings, message) for one careers link the user wants to add."""
    board = parse_ats_board(entry)
    if not board:
        return False, 0, "Paste a Greenhouse, Lever or Ashby careers link."
    name, slug = board
    statuses: list[int] = []

    async def note(response: httpx.Response) -> None:
        statuses.append(response.status_code)

    try:
        async with httpx.AsyncClient(
            timeout=15,
            headers={"User-Agent": _USER_AGENT},
            event_hooks={"response": [note]},
        ) as client:
            openings = len(await _FETCHERS[name](client, slug))
    except Exception:
        return False, 0, "Could not reach that careers page. Try again in a minute."
    if not openings:
        # A 404 means no such company; an empty list is a real one not hiring today.
        if statuses and all(s == 404 for s in statuses):
            return False, 0, f"No careers page found for {slug}. Check the link."
        return True, 0, f"Added. {slug} has 0 open jobs right now."
    return True, openings, f"{openings} open jobs found."


async def crawl_jobs_for_user_ats_boards(
    user: dict,
    max_stored: int | None = None,
    cache_max_age: int = search_cache.AUTO_MAX_AGE,
) -> dict:
    db = get_database()
    fresh = await db.users.find_one({"_id": ObjectId(user["_id"])})
    if fresh:
        user = fresh

    boards = boards_for_user(user)
    found = stored = skipped = new_old = 0
    old_days = age_prefs(user)["old"]
    errors: list[dict] = []
    if not boards:
        return {"found": 0, "stored": 0, "skipped": 0, "boards": 0, "errors": []}

    own = set(own_boards(user))
    # One search never stores more than this for one user, however many boards there are.
    cap = min(
        max_stored or settings.ats_max_stored_per_run, settings.ats_max_stored_per_run
    )

    def _at_cap() -> bool:
        return stored >= cap

    # Fetch every board at once but a few at a time. Cached boards cost nothing, and one
    # failing board is only its own result, never the whole search.
    gate = asyncio.Semaphore(max(1, settings.ats_board_concurrency))
    headers = {"User-Agent": _USER_AGENT, "Accept": "application/json"}

    async with httpx.AsyncClient(timeout=25, headers=headers) as client:

        async def load(ats: str, slug: str):
            async with gate:
                return await _board_listings(client, ats, slug, cache_max_age)

        loaded = await asyncio.gather(
            *(load(a, sl) for a, sl in boards), return_exceptions=True
        )

    failed_own = failed_shared = 0
    for (ats, slug), listings in zip(boards, loaded):
        if isinstance(listings, BaseException):
            print(f"[ats] {ats}:{slug} error: {type(listings).__name__}", flush=True)
            if (ats, slug) in own:
                failed_own += 1
            else:
                failed_shared += 1
    shared_total = len(boards) - len(own)
    # A broken company page is not the user's problem. Report only their own boards, or the
    # built-in set failing as a whole (no network, say).
    if failed_own or (shared_total and failed_shared == shared_total and not own):
        errors.append({"source": "ats", "kind": "network"})

    user_id = str(user["_id"])
    for (ats, slug), listings in zip(boards, loaded):
        if _at_cap():
            break
        if isinstance(listings, BaseException):
            continue
        mine = (ats, slug) in own
        per_board = _MAX_PER_BOARD if mine else settings.global_board_max_per_run
        print(f"[ats] {ats}:{slug} → {len(listings)} openings", flush=True)
        kept = 0
        for job in listings:
            if _at_cap() or kept >= per_board:
                break
            url = job.get("url") or ""
            title = job.get("title") or "Unknown Role"
            company = job.get("company") or slug
            full_text = job.get("full_text") or ""
            if mine:
                found += 1

            if not url or len(full_text) < 80:
                skipped += 1
                continue
            # The first listed location the user can work in.
            places = job.get("locations") or [job.get("location") or ""]
            # Cheap checks first: a built-in board lists hundreds of jobs for other people.
            location = next(
                (p for p in places if board_job_ok(user, title, p, full_text)), None
            )
            if location is None:
                skipped += 1
                continue
            if not _is_relevant_job(full_text, job.get("snippet") or "", user):
                skipped += 1
                continue
            if not mine:
                found += 1
            if await job_exists_for_user(
                db,
                user_id=user_id,
                url=url,
                title=title,
                company=company,
                location=location,
            ):
                skipped += 1
                continue

            posted_at = _posted_iso(job.get("posted_at"))
            doc = {
                "title": title,
                "url": url,
                "url_hash": hash_url(url),
                "content_fingerprint": content_fingerprint(title, company, location),
                "snippet": (job.get("snippet") or full_text)[:400],
                "full_text": full_text,
                "company": company,
                "location": location,
                "salary_text": "",
                "source": job["source"],
                "query": job.get("query") or f"{ats}:{slug}",
                "search_location": location,
                "crawled_at": datetime.now(timezone.utc),
                "posted_at": posted_at,
                "crawled_by": user_id,
                "ratings": {},
            }
            if not await insert_job_if_new(db, doc):  # another scraper stored it
                skipped += 1
                continue
            stored += 1
            kept += 1
            if listing_age(doc)[0] >= old_days:
                new_old += 1  # stored, but it opens in Old jobs: say so
            print(f"[ats] Stored: {title} @ {company} ({ats})", flush=True)

    return {
        "found": found,
        "stored": stored,
        "skipped": skipped,
        "boards": len(boards),
        "own_boards": len(own),
        "new_old": new_old,
        "errors": errors,
        "searched": any(not isinstance(r, BaseException) for r in loaded),
    }


if __name__ == "__main__":
    # Self-check: parse + live fetch (no DB).
    assert parse_ats_board("greenhouse:stripe") == ("greenhouse", "stripe")
    assert parse_ats_board("https://boards.greenhouse.io/stripe/") == (
        "greenhouse",
        "stripe",
    )
    assert parse_ats_board("https://jobs.ashbyhq.com/openai") == ("ashby", "openai")
    assert parse_ats_board("https://jobs.lever.co/unlimit/abc") == ("lever", "unlimit")

    async def _demo():
        async with httpx.AsyncClient(
            timeout=25, headers={"User-Agent": _USER_AGENT}
        ) as client:
            gh = await _fetch_greenhouse(client, "stripe")
            as_ = await _fetch_ashby(client, "openai")
            lv = await _fetch_lever(client, "unlimit")
            assert gh and gh[0]["url"] and len(gh[0]["full_text"]) > 80
            assert as_ and as_[0]["url"]
            assert lv and lv[0]["url"]
            print(
                f"ok greenhouse={len(gh)} ashby={len(as_)} lever={len(lv)} "
                f"sample={gh[0]['title']!r}"
            )

    asyncio.run(_demo())
