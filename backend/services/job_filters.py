"""The user's level against a job: titles clearly above it go to "Hidden by filters", and a
text that only asks for more years gets a mark. Worked out on every read, so nothing is
moved, and a new level applies at once."""

from __future__ import annotations

import re

from bson import ObjectId

from services.job_age import engaged_clause

# Written so Python and MongoDB read them the same way.
_SENIOR = [r"\b(?:senior|snr|sr)\b(?![\s-]*(?:care|living|citizen|cent))"]
_LEAD = [
    r"\blead\b(?![\s-]*gen)",
    r"\bprincipal\b",
    # "Staff Nurse" and "Staff Accountant" are entry jobs, "Technical Staff" is any level.
    r"\bstaff\s+(?:[\w-]+\s+){0,2}(?:engineer|developer|scientist|designer|architect)\b",
]
_EXEC = [
    r"\bhead of\b",
    r"\b(?:e|s|a)?vp\b",
    r"\bvice[\s-]president\b",
    r"\bchief\b",
    r"\bc[teif]o\b",
]
# Words that are also a job of their own: not a seniority for someone who does that job.
_AS_JOBS = {"manager": "junior", "architect": "lead", "director": "exec"}
# A title with one of these is never hidden.
_JUNIOR = (
    r"\b(?:junior|jr|graduate|grad|intern|internship|trainee|apprentice|apprenticeship"
    r"|entry[\s-]level)\b"
)
# "Assistant to the CEO" is not the CEO.
_NOT_AN_ASSISTANT = r"^(?!.*\b(?:assistant|secretary|support) (?:to|for)\b).*"

# Which groups are clearly above each level. "Senior" is one step from mid, so it stays.
_ABOVE = {
    "intern": ("junior", "lead", "exec"),
    "graduate": ("junior", "lead", "exec"),
    "junior": ("junior", "lead", "exec"),
    "mid": ("lead", "exec"),
    "senior": ("exec",),
}
_OLD_NAMES = {"entry": "junior", "lead": "senior"}


def _level(user: dict) -> str:
    value = str(user.get("experience_level") or "").strip().lower()
    return _OLD_NAMES.get(value, value)


def _above_regex(user: dict) -> str | None:
    groups = _ABOVE.get(_level(user))
    if not groups:
        return None
    patterns = {"junior": list(_SENIOR), "lead": list(_LEAD), "exec": list(_EXEC)}
    roles = " ".join(
        str(r)
        for r in [user.get("primary_role"), *(user.get("secondary_roles") or [])]
        if r
    ).lower()
    for word, group in _AS_JOBS.items():
        if word not in roles:
            patterns[group].append(rf"\b{word}\b")
    words = "|".join(p for g in groups for p in patterns[g])
    return f"{_NOT_AN_ASSISTANT}(?:{words})"


def level_hidden_query(user: dict) -> dict | None:
    """Mongo query for the jobs this user's level hides, or None when it hides none."""
    above = _above_regex(user)
    if not above:
        return None
    user_id = str(user["_id"])
    return {
        "title": {"$regex": above, "$options": "i"},
        "$nor": [
            # Anything the user did with a job keeps it where it is.
            *engaged_clause(user_id)["$or"],
            {f"status_at_{user_id}": {"$exists": True}},
            {"title": {"$regex": _JUNIOR, "$options": "i"}},
            {f"level_ok_{user_id}": True},  # "Show anyway"
            {"source": "manual"},  # they added it themselves
        ],
    }


def not_level_hidden(user: dict) -> dict:
    """Add to a query's "$and" to leave the hidden ones out."""
    hidden = level_hidden_query(user)
    return {"$nor": [hidden]} if hidden else {}


async def not_level_hidden_for(db, user_id: str) -> dict:
    """not_level_hidden for callers that only have the id."""
    user = ObjectId.is_valid(user_id) and await db.users.find_one(
        {"_id": ObjectId(user_id)},
        {"experience_level": 1, "primary_role": 1, "secondary_roles": 1},
    )
    return not_level_hidden(user) if user else {}


# More years than this is more than the level: mark the job, never hide it.
_YEARS_OK = {"intern": 2, "graduate": 2, "junior": 2, "mid": 5}
_SPAN = r"(\d{1,2})\s*(?:\+|(?:-|\u2013|to)\s*\d{1,2}\s*\+?)?\s*(?:years?|yrs?)\b"
_YEARS = (
    re.compile(_SPAN + r"(?=[^.\n;]{0,60}?\bexperience\b)", re.I),
    re.compile(r"\bexperience\b[^.\n;\d]{0,20}" + _SPAN, re.I),
)
_THE_COMPANY = re.compile(
    r"\b(?:we have|we've|we bring|with over|combined|has over)\s*(?:over\s+)?$", re.I
)


def years_asked(user: dict, text: str) -> int | None:
    """The years of experience the text asks for, when that is above the user's level."""
    ok = _YEARS_OK.get(_level(user))
    if ok is None:
        return None
    text = text or ""
    found = [
        int(m.group(1))
        for pattern in _YEARS
        for m in pattern.finditer(text)
        if not _THE_COMPANY.search(text[max(0, m.start() - 30) : m.start()])
    ]
    most = max((n for n in found if n <= 15), default=0)  # more is company history
    return most if most > ok else None


def above_level(user: dict, title: str, text: str) -> str | None:
    """Why this job is above the level the user saved, or None (also when they saved none)."""
    above = _above_regex(user)
    if above and re.search(above, title, re.I) and not re.search(_JUNIOR, title, re.I):
        return f"The job title is above your level ({_level(user)})"
    if years := years_asked(user, text):
        return (
            f"Asks for {years} years of experience, above your level ({_level(user)})"
        )
    return None
