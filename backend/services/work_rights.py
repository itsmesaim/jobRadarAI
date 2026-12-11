"""Work rights, decided in code from one saved answer instead of a model's guess.

The user answers once: "Can you work in <country> without sponsorship?"
(yes / no / complicated). A job is rejected for work rights only when its text
EXPLICITLY says no sponsorship AND the user answered no (for a job in the
country the answer is about). Every other combination is a plain note.
"""

from __future__ import annotations

import re

ANSWERS = ("yes", "no", "complicated")
LABELS = {"yes": "Yes", "no": "No", "complicated": "It's complicated"}

_NEG = r"(?:unable|not able|cannot|can't|can not|will not|won't|do not|does not|don't|doesn't|not)"
_NO_SPONSOR = [
    re.compile(r"\bno\s+(?:visa\s+)?sponsorship\b", re.I),
    re.compile(
        rf"\b{_NEG}\b[^.]{{0,40}}?\b(?:offer|provide|support|sponsor)\w*[^.]{{0,30}}?\b(?:visa|sponsorship|work permit|employment permit|work authori[sz]ation)",
        re.I,
    ),
    re.compile(r"\bsponsorship\s+(?:is|are)\s+(?:not|unavailable)\b", re.I),
    re.compile(r"\bwithout\s+(?:requiring\s+)?(?:visa\s+)?sponsorship\b", re.I),
    re.compile(r"\bnot\s+require\s+(?:visa\s+)?sponsorship\b", re.I),
]

# Country answers are matched against the job's location text. Small on purpose:
# an unknown location is treated as "not the same country" and only gets a note.
_COUNTRY_WORDS = {
    "ireland": ["ireland", "dublin", "cork", "galway", "limerick", "waterford"],
    "united kingdom": [
        "united kingdom",
        "uk",
        "england",
        "scotland",
        "wales",
        "london",
        "manchester",
        "edinburgh",
    ],
    "germany": ["germany", "berlin", "munich", "hamburg", "frankfurt"],
    "united states": [
        "united states",
        "usa",
        "us",
        "new york",
        "san francisco",
        "seattle",
        "austin",
    ],
    "canada": ["canada", "toronto", "vancouver", "montreal"],
    "netherlands": ["netherlands", "amsterdam", "rotterdam", "utrecht"],
    "australia": ["australia", "sydney", "melbourne", "brisbane"],
}
_ALIAS = {
    "uk": "united kingdom",
    "great britain": "united kingdom",
    "britain": "united kingdom",
    "usa": "united states",
    "us": "united states",
    "america": "united states",
    "deutschland": "germany",
    "holland": "netherlands",
    "republic of ireland": "ireland",
}


def says_no_sponsorship(text: str) -> str | None:
    """The sentence fragment that explicitly rules sponsorship out, or None."""
    for rx in _NO_SPONSOR:
        m = rx.search(text or "")
        if m:
            return m.group(0).strip()
    return None


def normalize_answer(value) -> str:
    v = str(value or "").strip().lower()
    return v if v in ANSWERS else ""


def _canon(country: str) -> str:
    c = (country or "").strip().lower()
    return _ALIAS.get(c, c)


def in_country(job: dict, country: str) -> bool:
    """Does the saved answer apply to this job? No country saved: it applies everywhere."""
    want = _canon(country)
    if not want:
        return True
    where = " ".join(str(job.get(k) or "") for k in ("location", "country")).lower()
    words = _COUNTRY_WORDS.get(want, [want])
    return any(re.search(rf"\b{re.escape(w)}\b", where) for w in words)


def prompt_line(user: dict) -> str:
    country = (user.get("visa_country") or "").strip() or "the target country"
    ans = normalize_answer(user.get("can_work_without_sponsorship"))
    return (
        f"Can work in {country} without sponsorship: {LABELS.get(ans, 'not answered')}"
    )


def apply(rating: dict, job: dict, user: dict, jd_text: str) -> dict:
    phrase = says_no_sponsorship(jd_text)
    if not phrase:
        return rating
    ans = normalize_answer(user.get("can_work_without_sponsorship"))
    if ans == "yes":
        return rating
    if ans == "no" and in_country(job, user.get("visa_country") or ""):
        rating["auto_reject"] = True
        rating["structural_mismatch"] = True
        rating["score"] = min(int(rating.get("score") or 0), 2)
        rating["work_rights_note"] = (
            f'The posting says "{phrase}" and you told us you cannot work there without sponsorship.'
        )
        rating["verdict"] = "Needs sponsorship and the posting offers none. " + (
            rating.get("verdict") or ""
        )
        return rating
    why = "you have not told us" if not ans else "you answered it's complicated"
    rating["work_rights_note"] = (
        f'The posting says "{phrase}". Check you can work there: {why} whether you need sponsorship.'
    )
    return rating
