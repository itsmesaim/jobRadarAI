"""The job's key terms, extracted once per job text, model and prompt version, so
the keyword count does not change between runs of the same input."""

from __future__ import annotations

import hashlib

from pydantic import BaseModel

from database import get_database

from services.prompt_safety import fence

PROMPT_VERSION = "1"
SYSTEM = (
    "List the tools, skills, named methods and certifications the job posting asks for, "
    "each copied as the posting writes it. Never a duty, the job title, a place or a soft "
    "skill. No duplicates."
)


class JobKeywords(BaseModel):
    terms: list[str]


async def keywords(job_text: str, model: str, ask) -> list[str]:
    """Empty list when extraction fails; the caller then uses the ATS pass's terms."""
    key = hashlib.sha256(f"{PROMPT_VERSION}|{model}|{job_text}".encode()).hexdigest()
    try:
        cache = get_database().jd_keywords
        hit = await cache.find_one({"_id": key})
    except Exception:  # no database: extract without caching
        cache, hit = None, None
    if hit:
        return hit["terms"]
    out = await ask(JobKeywords, SYSTEM, fence("JOB DESCRIPTION", job_text), "keywords")
    terms = list(out.terms) if out else []
    if terms and cache is not None:
        await cache.update_one({"_id": key}, {"$set": {"terms": terms}}, upsert=True)
    return terms
