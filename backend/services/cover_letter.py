"""Cover letter v2 layout: one place that turns the structured parts into a letter,
so the pack text and the PDF always read the same.

The letter never mentions missing skills or experience. Gaps live in `gaps_named`, which is a
private "gaps and prep" list for the candidate: shown only inside the app, never printed in
the letter or the PDF.
"""

from __future__ import annotations


def paragraphs(cl) -> list[str]:
    """Two paragraphs: proof, then why this job plus the close. No gap statements."""
    why = (getattr(cl, "why_this_job", "") or "").strip()
    groups = [
        [cl.strongest_match, cl.concrete_example],
        [why, cl.close],
    ]
    out = [" ".join(p.strip() for p in g if p and p.strip()) for g in groups]
    return [p for p in out if p]


def gaps_and_prep(cl) -> list[str]:
    """The candidate's private notes: what the job wants that the CV does not show, and how to prepare."""
    return [
        g.strip() for g in (getattr(cl, "gaps_named", None) or []) if g and g.strip()
    ]


def render(cl, *, name: str, company: str = "") -> str:
    body = "\n\n".join(paragraphs(cl))
    return f"Dear Hiring Team,\n\n{body}\n\nBest regards,\n{name}\n"
