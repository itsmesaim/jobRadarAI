"""What to search for, and a quick relevance check before a found job is stored.
Shared by the Jooble and JSearch crawlers."""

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


def is_relevant_job(full_text: str, user: dict) -> bool:
    """Lightweight relevance gate before persisting job."""
    text = full_text.lower()

    key_skills = user.get("key_skills", [])
    if not key_skills:
        cv = user.get("cv", {})
        structured = cv.get("structured", {})
        all_skills = flatten_skills(structured.get("skills", []))
        skip = {"HTML5", "CSS3", "Git / GitHub", "Postman", "Agile / Scrum"}
        key_skills = [s for s in all_skills if s not in skip][:5]

    if key_skills:
        matches = sum(1 for sk in key_skills if _mentions(sk, text))
        primary = user.get("primary_role", "").lower()
        if matches == 0 and primary and not _mentions(primary.split()[0], text):
            return False

    return True
