"""Work rights, decided in code from one saved answer instead of a model's guess.

The user answers once: "Can you work in <country> without sponsorship?"
(yes / no / complicated). A job is rejected for work rights only when its text
EXPLICITLY says no sponsorship AND the user answered no (for a job in the
country the answer is about). Every other combination is a plain note.
"""

from __future__ import annotations

import re

from services.places import in_english

ANSWERS = ("yes", "no", "complicated")
LABELS = {"yes": "Yes", "no": "No", "complicated": "It's complicated"}

# Every gap stops at a comma or a full stop, so a "not" in one clause cannot reach the
# "sponsorship" of the next ("we don't just offer pay, we also sponsor").
_NEG = (
    r"\b(?:unable to|not able to|not in a position to|cannot|can't|can not|will not|won't|"
    r"do not|does not|don't|doesn't)\b(?!\s+(?:just|only|merely|worry|hesitate))"
)
_VISA = (
    r"(?:visas?|sponsorship|work permits?|employment permits?|work authori[sz]ation)"
)
_ADVERB = r"(?:(?:currently|presently|unfortunately|also|at this time)\s+)?"
_NO_SPONSOR = [
    re.compile(p, re.I)
    for p in (
        r"\bno\s+(?:visa\s+)?sponsorship\b"
        r"(?!\s+(?:is\s+)?(?:needed|required|necessary|experience))",
        rf"{_NEG}[^.,;:!?\n]{{0,40}}?\b(?:offer|provide|support|sponsor)\w*"
        rf"[^.,;:!?\n]{{0,30}}?\b{_VISA}",
        # "sponsor" with no visa word after it
        rf"{_NEG}\s+{_ADVERB}(?:be able to\s+)?sponsor\b"
        r"(?=\s*(?:$|[.,;:!)\n]|or\b|at this|for this|any (?:visa|applicant|candidate)|"
        r"applicants?\b|candidates?\b|visas?\b|work\b|employment\b|new\b|international\b))",
        r"\b(?:not eligible for|does not qualify for|doesn't qualify for|ineligible for|"
        r"not open to)\s+(?:\w+\s+){0,2}?sponsorship\b",
        r"\bsponsorship[^\S\n]*(?:[:\u2013-][^\S\n]*(?:no\b|none\b)|"
        rf"(?:[:\u2013-]\s*)?(?:(?:is|are)\s+)?{_ADVERB}(?:unavailable\b|"
        r"not\s+(?:be\s+)?(?:available|offered|provided|possible|an option))|"
        r"(?:cannot|can't|can not|will not|won't)\s+be\s+(?:offered|provided))",
        r"\b(?:requiring|who require|in need of)\s+(?:visa\s+)?sponsorship\s+"
        r"(?:will not|cannot|won't)\s+be\s+considered",
        r"\bwithout\s+(?:requiring\s+)?(?:visa\s+)?sponsorship\b",
        r"\bnot\s+require\s+(?:visa\s+)?sponsorship\b",
    )
]
# A plain offer in the same post: the two disagree, so the user checks instead.
_OFFER = [
    re.compile(p, re.I)
    for p in (
        r"\bwe\s+(?:(?:can|will|do|also|happily)\s+){0,2}(?:offer|provide|sponsor|support)\b"
        rf"(?:[^.,;:!?\n]{{0,30}}?\b{_VISA}|\s+everyone\b)",
        r"(?<!no )\b(?:visa\s+)?sponsorship\s+(?:is\s+)?(?:available|offered|provided)\b",
    )
]


# Country answers are matched against the job's location text. Small on purpose:
# an unknown location is treated as "not the same country" and only gets a note.
_COUNTRY_WORDS = {
    "india": [
        "india",
        "bangalore",
        "bengaluru",
        "mumbai",
        "hyderabad",
        "delhi",
        "pune",
        "chennai",
    ],
    "united arab emirates": [
        "united arab emirates",
        "uae",
        "dubai",
        "abu dhabi",
        "sharjah",
    ],
    "saudi arabia": ["saudi arabia", "riyadh", "jeddah", "dammam"],
    "qatar": ["qatar", "doha"],
    "ireland": ["ireland", "dublin", "cork", "galway", "limerick", "waterford"],
    "united kingdom": [
        "united kingdom",
        "northern ireland",
        "belfast",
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
    "uae": "united arab emirates",
    "great britain": "united kingdom",
    "britain": "united kingdom",
    "usa": "united states",
    "us": "united states",
    "america": "united states",
    "deutschland": "germany",
    "holland": "netherlands",
    "republic of ireland": "ireland",
}


def has_word(text: str, word: str) -> bool:
    """Whole word, in any listed language, and "Northern Ireland" is not "Ireland"."""
    text = in_english(text)
    if (english := in_english(word)) != word:
        word = english.split(",")[0]
    skip = r"(?<!northern )" if word == "ireland" else ""
    return bool(re.search(rf"{skip}\b{re.escape(word)}\b", text, re.I))


def _find(patterns: list, text: str) -> str | None:
    text = (text or "").replace("\u2019", "'")
    for rx in patterns:
        if m := rx.search(text):
            return " ".join(m.group(0).split())
    return None


def says_no_sponsorship(text: str) -> str | None:
    """The sentence fragment that explicitly rules sponsorship out, or None."""
    return _find(_NO_SPONSOR, text)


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
    return any(has_word(where, w) for w in words)


def _answer(user: dict, job: dict | None) -> tuple[str, str, bool]:
    """(country, yes|no|complicated|"", does the answer apply to this job)."""
    if user.get("markets") is None:  # saved before country cards: the one old answer
        country = (user.get("visa_country") or "").strip()
        applies = in_country(job or {}, country)
        return (
            country,
            normalize_answer(user.get("can_work_without_sponsorship")),
            applies,
        )

    from services.markets import work_market  # markets imports this module

    card = work_market(user, job)
    if not card:
        return "", "", False
    ans = {"not_needed": "yes", "needed": "no"}.get(
        card.get("sponsorship"), card.get("sponsorship") or ""
    )
    return card["country"], ans, True


def prompt_line(user: dict, job: dict | None = None) -> str:
    country, ans, _ = _answer(user, job)
    return (
        f"Can work in {country or 'the target country'} without sponsorship: "
        f"{LABELS.get(ans, 'not answered')}"
    )


def apply(rating: dict, job: dict, user: dict, jd_text: str) -> dict:
    phrase = says_no_sponsorship(jd_text)
    if not phrase:
        return rating
    _, ans, applies = _answer(user, job)
    if ans == "yes":
        return rating
    if offer := _find(_OFFER, jd_text):
        rating["work_rights_note"] = (
            f'The posting says "{phrase}" but also "{offer}". Check which applies to this role.'
        )
        return rating
    if ans == "no" and applies:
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
