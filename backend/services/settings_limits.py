"""Length and content limits for the settings a user types.

Nothing is cut: a value over a limit is refused with a message. A value that is already
saved may be sent back as it is, so an old long one never blocks a save.
The frontend mirrors these numbers in frontend/src/utils/limits.ts.
"""

from __future__ import annotations

import re
import unicodedata

ROLE_MAX = 80
CITY_MAX = 60
NAME_MIN, NAME_MAX = 2, 80  # as at sign-up
LOCATION_MAX = 100

# field: (name shown to the user, characters)
TEXT = {
    "primary_role": ("Primary role", ROLE_MAX),
    "nationality": ("Nationality", 60),
    "visa_status": ("Visa status", 100),
    "work_authorization": ("Work authorisation", 200),
    "timezone": ("Timezone", 64),
    "rating_provider": ("Model", 200),
    "rating_model": ("Model", 200),
    "apply_pack_provider": ("Model", 200),
    "apply_pack_model": ("Model", 200),
    "cv_parsing_provider": ("Model", 200),
    "cv_parsing_model": ("Model", 200),
}
# field: (name shown to the user, characters per entry, entries)
LISTS = {
    "secondary_roles": ("Other role", ROLE_MAX, 10),
    "key_skills": ("Skill", 60, 30),
    "avoid_industries": ("Industry", 80, 20),
    "showcase_projects": ("Project name", 200, 12),
    "ats_boards": ("Career page", 300, 40),
}
ROLE_FIELDS = ("primary_role", "secondary_roles")

_LINK = re.compile(
    r"https?://|ftp://|\bwww\.|\b[\w-]+\.(?:com|org|ie|co\.uk|co\.in)\b"
    r"|\b[\w-]+\.(?:io|co|uk|in|ae|ai|dev|app|ly|me)/",
    re.I,
)
# Emoji parts that are not "symbol, other" by category.
_EMOJI_MARKS = {"\ufe0f", "\u20e3"}
# Reorder or hide text. The joiners Arabic and Persian use (U+200C, U+200D) are not here.
_BIDI = {chr(c) for c in (*range(0x202A, 0x202F), *range(0x2066, 0x206A))}


def role_problem(role: str) -> str | None:
    """Why this is not a job title, or None. C++, C#, .NET, UI/UX, R&D and Arabic pass."""
    if any(unicodedata.category(c) in ("Cc", "Cs", "Co") or c in _BIDI for c in role):
        return "has hidden or control characters"
    if any(unicodedata.category(c) == "So" or c in _EMOJI_MARKS for c in role):
        return "cannot have emojis or symbols"
    if _LINK.search(role):
        return "cannot be a web address"
    if not any(c.isalpha() for c in role):
        return "needs at least one letter"
    return None


def _long(name: str, value: str, limit: int) -> str | None:
    if len(value) <= limit:
        return None
    return f"{name} is {len(value)} characters. The limit is {limit}."


def settings_problem(sent: dict, saved: dict) -> str | None:
    """The first limit broken by a changed value in `sent`, as a message."""
    for field, (name, limit) in TEXT.items():
        value = sent.get(field)
        if not value or value == saved.get(field):
            continue
        if problem := _long(name, value, limit):
            return problem
        if field in ROLE_FIELDS and value.strip() and (why := role_problem(value)):
            return f"{name} {why}."
    for field, (name, limit, count) in LISTS.items():
        values = sent.get(field)
        if values is None:
            continue
        before = saved.get(field) if isinstance(saved.get(field), list) else []
        if len(values) > max(count, len(before)):
            return f"{name}: up to {count} entries."
        for value in values:
            # A primary role moved to the list, or the other way round, is not new text.
            if value in before or (
                field in ROLE_FIELDS and value == saved.get("primary_role")
            ):
                continue
            if problem := _long(name, value, limit):
                return problem
            if field in ROLE_FIELDS and value.strip() and (why := role_problem(value)):
                return f'{name} "{value}" {why}.'
    return None


def contact_problem(contact: dict) -> str | None:
    """Why a changed name or CV location cannot be printed, or None. An empty location
    leaves it off the CV; a CV needs a name."""
    for key, label, limit in (
        ("name", "Name", NAME_MAX),
        ("location", "Location", LOCATION_MAX),
    ):
        value = contact.get(key)
        if value is None:
            continue
        if key == "name" and len(value) < NAME_MIN:
            return f"Name needs at least {NAME_MIN} characters."
        if problem := _long(label, value, limit):
            return problem
        if value and (why := role_problem(value)):  # hidden characters, emojis, links
            return f"{label} {why}."
    return None


def city_problem(cards: list[dict], saved_cards: list[dict]) -> str | None:
    saved = {city for card in saved_cards for city in card.get("cities") or []}
    for card in cards:
        for city in card.get("cities") or []:
            if city not in saved and (problem := _long("City", city, CITY_MAX)):
                return problem
    return None
