"""What to search for, and a quick relevance check before a found job is stored.
Shared by the Jooble and JSearch crawlers."""

import re

from services.ats_boards_crawler import (
    _NEARBY,
    _NOT_BUILDING,
    _TEAM_SPLIT,
    _role_words,
    _target_roles,
    names_other_stack,
    title_matches_role,
)
from services.cv_parser import flatten_skills, search_skills_from_cv
from services.jooble_crawler import _mentions


def build_search_terms(user: dict) -> list[str]:
    roles = [
        r.strip()
        for r in [user.get("primary_role"), *(user.get("secondary_roles") or [])]
        if r and str(r).strip()
    ]
    level = user.get("experience_level")
    if level in ("intern", "graduate"):
        roles = [role if level in role.lower() else f"{level} {role}" for role in roles]

    key_skills = user.get("key_skills", [])
    if not key_skills:
        cv = user.get("cv", {})
        structured = cv.get("structured", {})
        key_skills = search_skills_from_cv(structured.get("skills", []))

    terms = []
    for role in roles:
        terms.append(role)
        if key_skills:
            for skill in key_skills[:3]:
                terms.append(f"{role} {skill}")
            if len(key_skills) >= 2:
                terms.append(f"{key_skills[0]} {key_skills[1]} developer")
    if not roles:
        terms.extend(key_skills[:5])

    seen = set()
    unique = [t for t in terms if not (t in seen or seen.add(t))]
    return unique[:10]


# Engineer titles close enough to a software role for the skills in the text to decide.
_SOFTWARE_ENGINEERING = {
    "engineer", "platform", "cloud", "devops", "ai", "ml", "product", "systems",
    "integration", "api", *_NEARBY,
}  # fmt: skip


def _job_noun(role: str) -> str:
    """What the job is: "nurse" for "Registered Nurse", "engineer" for a developer."""
    words = _role_words(role)
    ordered = [w for w in re.findall(r"[a-z0-9+#]+", role.lower()) if w in words]
    if "engineer" in words:
        return "engineer"
    return ordered[-1] if ordered else ""


def is_relevant_job(title: str, full_text: str, user: dict) -> bool:
    """Relevance gate before storing a job. A title that matches the target role is
    enough. A merely close title also needs two of the user's skills in the text."""
    skills = user.get("key_skills") or []
    if not skills:
        structured = (user.get("cv") or {}).get("structured", {})
        skip = {"HTML5", "CSS3", "Git / GitHub", "Postman", "Agile / Scrum"}
        all_skills = flatten_skills(structured.get("skills", []))
        skills = [s for s in all_skills if s not in skip][:5]
    roles = _target_roles(user)
    if names_other_stack(user, title, full_text):
        return False
    if roles and title_matches_role({**user, "key_skills": skills}, title):
        return True

    text = full_text.lower()
    named = sum(1 for sk in skills if _mentions(sk, text))
    enough = bool(skills) and named >= min(2, len(skills))
    if not roles:
        return enough or not skills
    head = _role_words(_TEAM_SPLIT.split(title, maxsplit=1)[0])
    wanted = set().union(*(_role_words(r) for r in roles))
    if not enough or head & (_NOT_BUILDING - wanted):
        return False
    nouns = {_job_noun(r) for r in roles}
    if "engineer" in nouns and "engineer" in head and head <= _SOFTWARE_ENGINEERING:
        return True
    return bool((nouns - {"engineer"}) & head)
