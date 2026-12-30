"""Cover letter v2 layout: one place that turns the structured parts into a letter,
so the pack text and the PDF always read the same.

The letter never mentions missing skills or experience. Gaps live in `gaps_named`, which is a
private "gaps and prep" list for the candidate: shown only inside the app, never printed in
the letter or the PDF.
"""

from __future__ import annotations

import re

# Words a sentence cannot end on. With a full stop only the surest ones count.
_OPEN_END = re.compile(
    r"\b(?:and|or|but|the|an?|my|your|our|their|its|including|such as|because|"
    r"(?:it|the (?:role|post|posting|job)) also \w+)$",
    re.I,
)
_OPEN_END_BARE = re.compile(
    r"[,;:(\-]$|\b(?:how|that|which|who|where|when|while|with|to|of|for|in|on|at|by|from|"
    r"as|is|are|was|were|has|have|had|can|could|will|would|should)$",
    re.I,
)


def finished(text: str) -> str:
    """The text without a last sentence that breaks off. A whole sentence that only lacks
    its full stop gets one."""
    parts = re.split(r"(?<=[.!?])\s+", (text or "").strip())
    last = parts[-1]
    if not last:
        return ""
    ended = re.search(r"[.!?][\"')\]\u201d\u2019]*$", last)
    words = last[: ended.start()] if ended else last
    if _OPEN_END.search(words) or (not ended and _OPEN_END_BARE.search(words)):
        return " ".join(parts[:-1])
    return " ".join(parts) + ("" if ended else ".")


def paragraphs(cl) -> list[str]:
    """Two paragraphs: proof, then why this job plus the close. No gap statements."""
    why = getattr(cl, "why_this_job", "")
    groups = [
        [cl.strongest_match, cl.concrete_example],
        [why, cl.close],
    ]
    out = [" ".join(t for p in g if (t := finished(p))) for g in groups]
    return [p for p in out if p]


def gaps_and_prep(cl) -> list[str]:
    """The candidate's private notes: what the job wants that the CV does not show, and how to prepare."""
    return [
        g.strip() for g in (getattr(cl, "gaps_named", None) or []) if g and g.strip()
    ]


def render(cl, *, name: str, company: str = "") -> str:
    body = "\n\n".join(paragraphs(cl))
    return f"Dear Hiring Team,\n\n{body}\n\nBest regards,\n{name}\n"
