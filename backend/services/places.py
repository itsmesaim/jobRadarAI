"""Turns place names of any listed language into English, so one matcher does the rest."""

from __future__ import annotations

import re
from functools import lru_cache

from services.place_names import IGNORED_MARKS, PLACES, SAME_LETTERS


def _pattern(name: str) -> str:
    """The name, with the letters people swap, the marks they add and loose spacing."""
    marks = f"[{IGNORED_MARKS}]*"
    out = []
    for word in name.split():
        letters = []
        for ch in word:
            group = next((g for g in SAME_LETTERS if ch in g), None)
            letters.append((f"[{group}]" if group else re.escape(ch)) + marks)
        out.append("".join(letters))
    return r"[\s\-]+".join(out)


def _index() -> tuple[re.Pattern, list[str]]:
    """One pattern for every other name, longest first, and the English of each."""
    rows = [
        (name, f"{english}, {country}" if country else english)
        for english, country, others in PLACES
        for name in others
    ]
    rows.sort(key=lambda r: len(r[0]), reverse=True)
    pattern = "|".join(f"({_pattern(name)})" for name, _ in rows)
    return re.compile(rf"(?<!\w)(?:{pattern})(?!\w)", re.I), [e for _, e in rows]


_INDEX = _index()


@lru_cache(maxsize=4096)
def in_english(text: str) -> str:
    """ "دبي" -> "Dubai, United Arab Emirates". Text without a listed name is unchanged."""
    pattern, english = _INDEX
    return pattern.sub(lambda m: english[m.lastindex - 1], text)


def search_pattern(query: str, english: str | None = None) -> str:
    """A database pattern for a typed search: the words as typed, and when they are one
    listed place, its other names. `english` is the place when the query is a short form.
    """
    query = query.strip()
    names = [re.escape(query)]
    wanted = (english or in_english(query)).split(",")[0].casefold()
    for place, _, others in PLACES:
        if place.casefold() == wanted:
            if in_english(query) != query:
                names.append(re.escape(place))
            names += [_pattern(name) for name in others]
    return "|".join(names)
