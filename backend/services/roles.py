"""Which CV job a tailored role stands for. Never match on the employer alone: someone
promoted inside one company has two jobs there."""

import re


def _get(obj, key):
    value = obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)
    return value or ""


def _norm(value) -> str:
    return " ".join(str(value).lower().split())


def _words(role) -> set[str]:
    texts = [
        b if isinstance(b, str) else _get(b, "text")
        for b in _get(role, "bullets") or []
    ]
    return set(re.findall(r"\w{3,}", " ".join(texts).lower()))


def match_roles(roles: list, originals: list) -> list[int | None]:
    """For each role, the index in `originals` it stands for, None for an unknown employer.

    Within one employer: title and start when given, then shared bullet words, then order.
    Each original is taken once; a surplus role shares the one it is closest to."""
    pairs = []
    for i, role in enumerate(roles):
        for j, original in enumerate(originals):
            if _norm(_get(role, "company")) != _norm(_get(original, "company")):
                continue
            same = [
                bool(_get(role, key))
                and _norm(_get(role, key)) == _norm(_get(original, key))
                for key in ("title", "start")
            ]
            shared = len(_words(role) & _words(original))
            pairs.append(((*same, shared, -abs(i - j)), i, j))
    pairs.sort(key=lambda p: p[0], reverse=True)
    out: list[int | None] = [None] * len(roles)
    taken: set[int] = set()
    for _, i, j in pairs:
        if out[i] is None and j not in taken:
            out[i] = j
            taken.add(j)
    for _, i, j in pairs:  # more entries than jobs: the closest one
        if out[i] is None:
            out[i] = j
    return out


def originals_for(roles: list, originals: list) -> list:
    """match_roles, giving the CV entries themselves ({} for an unknown employer)."""
    return [{} if j is None else originals[j] for j in match_roles(roles, originals)]


def labels(roles: list) -> list[str]:
    """The company, with the title added only where one company appears twice."""
    companies = [_norm(_get(r, "company")) for r in roles]
    return [
        (
            f"{_get(r, 'company')}, {_get(r, 'title')}"
            if companies.count(c) > 1 and _get(r, "title")
            else str(_get(r, "company"))
        )
        for r, c in zip(roles, companies)
    ]
