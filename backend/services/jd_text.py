"""Job description quality helpers - detect stubs and enrich from URLs."""

from __future__ import annotations

import re

from config import settings

MIN_JD_LENGTH = 200
# How much of a job post a model is shown. One number, so the rating, chat, pack, claim
# check and brief all judge the same text. Nearly every post fits.
JD_PROMPT_CHARS = 20000
_ALWAYS = 12000  # of a longer post, the first part no step may lose
# $unset this wherever a job's text is replaced: both were made from the old text.
MADE_FROM_TEXT = {"jd_embedding": "", "jd_chunks": ""}
# A preview is a few hundred characters that stop mid-sentence. Longer text that happens to
# end in "..." is a writer's style.
MAX_PREVIEW_LENGTH = 1500
_CUT_END = re.compile(
    r"(?:\.\.\.|\u2026)\]?\s*(?:(?:read|see|view|show)\s+more\W*)?$", re.I
)


_LEFT_OUT = "\n\n[part of this long post was left out here]\n\n"


def fit_jd(text: str | None) -> str:
    """The job post as a model is shown it: whole when it fits, else its start and its end
    with a note between them. No guessing which part holds the requirements."""
    text = text or ""
    if len(text) <= JD_PROMPT_CHARS:
        return text
    end = JD_PROMPT_CHARS - _ALWAYS - len(_LEFT_OUT)
    return text[:_ALWAYS] + _LEFT_OUT + text[-end:]


def is_cut_off(text: str) -> bool:
    """True for a preview of a job post: short and ending where it was cut."""
    text = (text or "").strip()
    return len(text) < MAX_PREVIEW_LENGTH and bool(_CUT_END.search(text))


def is_incomplete_jd(text: str) -> bool:
    """True when stored text is too thin to rate or copy as a real JD."""
    text = (text or "").strip()
    if len(text) < MIN_JD_LENGTH:
        return True
    # LinkedIn crawler stub pattern (title/company/location only)
    if text.startswith("Job title:") and "Source listing:" in text:
        return True
    return False


def is_short_preview(job: dict) -> bool:
    """A job from a switched-off Jooble that nobody has pasted the full text into."""
    return (
        not settings.jooble_enabled
        and job.get("source") == "jooble"
        and not job.get("jd_pasted")
    )


def no_short_previews() -> dict:
    """The same rule as a Mongo clause, for queues and digests. {} when Jooble is on."""
    if settings.jooble_enabled:
        return {}
    return {"$nor": [{"source": "jooble", "jd_pasted": {"$ne": True}}]}


async def enrich_jd_from_url(url: str) -> dict | None:
    """Best-effort fetch of the full JD from the listing URL: its "text" and "guess_text".
    Returns None on failure."""
    if not url:
        return None
    try:
        from services.url_fetch import fetch_job_page_text

        result = await fetch_job_page_text(url)
        if is_incomplete_jd(result.get("text") or ""):
            return None
        return result
    except Exception:
        return None
