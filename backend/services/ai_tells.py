"""The strongest AI-writing tells, found in plain code (no model).

Only patterns that are rare in human CVs and letters. Gap sentences are not scanned:
"I have not used X, but ..." is honest, not a tell.
"""

from __future__ import annotations

import re

_BANNED = re.compile(
    r"\b(leverag(?:e|ed|es|ing)|spearhead(?:ed|s|ing)?|robust|seamless(?:ly)?|results-driven|"
    r"passionate|delv(?:e|ed|es|ing)|testament|pivotal)\b",
    re.I,
)
_NOT_X_BUT_Y = re.compile(
    r"\bnot\s+(?:just|only|merely|simply)\b[^.;]{1,70}?[,;]?\s*\b(?:but|it'?s|it is)\b"
    r"|\b(?:isn'?t|is not|wasn'?t|was not)\s+(?:just\s+)?[^.;,]{1,50}[,;]\s*(?:it|this|that)(?:'s| is| was)\b",
    re.I,
)
_TAIL = re.compile(
    r",\s*(?:ensuring|showcasing|fostering|highlighting|underscoring)\b", re.I
)
_TAIL_NEGATION = re.compile(
    r",\s*(?:with\s+)?no\s+[a-z]+(?:\s+[a-z]+)?\s*[.!]?\s*$", re.I
)

STACCATO_WORDS = 5
STACCATO_RUN = 3
SAME_LENGTH_MIN_BULLETS = 4
SAME_LENGTH_SPREAD = 2  # words between the shortest and longest bullet


def _sentences(text: str) -> list[str]:
    return [
        s for s in re.split(r"(?<=[.!?])\s+|\n+", (text or "").strip()) if s.strip()
    ]


def _scan(text: str) -> list[tuple[str, str]]:
    out = [("banned word", m.group(0)) for m in _BANNED.finditer(text or "")]
    for pat, kind in ((_NOT_X_BUT_Y, "not-X-but-Y"), (_TAIL, "participle tail")):
        out += [(kind, m.group(0).strip()) for m in pat.finditer(text or "")]
    for sent in _sentences(text):
        m = _TAIL_NEGATION.search(sent)
        if m:
            out.append(("tailing negation", m.group(0).strip(" ,")))
    run = 0
    for sent in _sentences(text):
        run = run + 1 if len(sent.split()) <= STACCATO_WORDS else 0
        if run == STACCATO_RUN:
            out.append(("staccato run", sent.strip()))
    return out


def find_tells(
    *,
    summary: str,
    roles: list[list[str]],
    projects: list[list[str]],
    letter_parts: list[str],
) -> list[tuple[str, str, str]]:
    """(where, kind, snippet). `roles`/`projects` are lists of bullet lists."""
    hits: list[tuple[str, str, str]] = []
    for kind, snip in _scan(summary):
        hits.append(("cv", kind, snip))
    for bullets in [*roles, *projects]:
        for b in bullets:
            for kind, snip in _scan(b):
                if kind != "staccato run":  # one bullet is one sentence
                    hits.append(("cv", kind, snip))
        if len(bullets) >= SAME_LENGTH_MIN_BULLETS:
            lens = [len(b.split()) for b in bullets]
            if max(lens) - min(lens) <= SAME_LENGTH_SPREAD:
                hits.append(
                    (
                        "cv",
                        "same-length bullets",
                        f"{len(bullets)} bullets of {min(lens)}-{max(lens)} words",
                    )
                )
    for part in letter_parts:
        for kind, snip in _scan(part):
            hits.append(("letter", kind, snip))
    return hits
