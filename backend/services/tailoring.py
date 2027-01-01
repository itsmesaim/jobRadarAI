"""Tailoring a CV is choosing and ordering what it already says. A bullet keeps the
input's wording unless the rewrite brings in the job's own term; bullets and
projects are ordered by the model's ranking, accepted only when it is complete."""

from __future__ import annotations

import re

from pydantic import BaseModel

from services.roles import originals_for
from services.prompt_safety import fence
from services.bullet_review import MIN_SOURCE_OVERLAP, _best_source, _same_language


def _uses(term: str, text: str) -> bool:
    return bool(re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text, re.I))


def _sources(entries: list, key: str, name: str) -> list[str]:
    return [
        b
        for e in entries or []
        if (e.get(key) or "").strip().lower() == name.strip().lower()
        for b in e.get("bullets") or []
    ]


def _settle(
    texts: list[str], pool: list[str], terms: list[str], cv: dict
) -> list[str | None]:
    """Per bullet: its text, its source's text, or None for a second use of one source."""
    from services.apply_pack import _tokens

    if not _same_language(pool, cv):
        return list(texts)  # the CV's own wording is not in the pack's language
    used, out = set(), []
    for text in texts:
        source, score = _best_source(text, pool)
        # A rewrite that pads a short source overlaps it little but contains all of it.
        held = [b for b in pool if _tokens(b) and _tokens(b) <= _tokens(text)]
        if held:
            source, score = max(held, key=len), 1.0
        if not source or score < MIN_SOURCE_OVERLAP:
            out.append(text)  # no clear source: the claim check decides
            continue
        if source in used:
            out.append(None)
            continue
        used.add(source)
        brings_term = any(_uses(t, text) and not _uses(t, source) for t in terms)
        out.append(text if brings_term else source)
    return out


def keep_source_wording(content, cv: dict, terms: list[str]):
    out = content.model_copy(deep=True)
    jobs = originals_for(out.tailored_experience, cv.get("experience") or [])
    for role, job in zip(out.tailored_experience, jobs):
        pool = [b for b in job.get("bullets") or [] if b]
        settled = _settle([b.text for b in role.bullets], pool, terms, cv)
        role.bullets = [
            b.model_copy(update={"text": t}) for b, t in zip(role.bullets, settled) if t
        ]
    for project in out.selected_projects:
        pool = _sources(cv.get("projects"), "name", project.name)
        project.bullets = [t for t in _settle(project.bullets, pool, terms, cv) if t]
    return out


class Ranking(BaseModel):
    bullet_ids: list[str]
    project_ids: list[str]


RANK_SYSTEM = (
    "Order a candidate's CV bullets and projects by how relevant each is to the job, most "
    "relevant first. Weigh what the job's duties and requirements ask for, not repeated "
    "keywords, and treat measurable results (numbers, sizes, before and after) as strong "
    "evidence. Return every bullet ID once in bullet_ids and every project ID once in "
    "project_ids. Never invent, repeat or leave out an ID."
)


def _cv_order(content, cv: dict):
    """The writer's order is not the user's: put bullets and projects back in CV order."""
    out = content.model_copy(deep=True)

    def position(text: str, pool: list[str]) -> int:
        source, _ = _best_source(text, pool)
        return pool.index(source) if source else len(pool)

    jobs = originals_for(out.tailored_experience, cv.get("experience") or [])
    for role, job in zip(out.tailored_experience, jobs):
        pool = [b for b in job.get("bullets") or [] if b]
        role.bullets.sort(key=lambda b: position(b.text, pool))
    for project in out.selected_projects:
        pool = _sources(cv.get("projects"), "name", project.name)
        project.bullets.sort(key=lambda b: position(b, pool))
    names = [(p.get("name") or "").strip().lower() for p in cv.get("projects") or []]
    out.selected_projects.sort(
        key=lambda p: (
            names.index(p.name.strip().lower())
            if p.name.strip().lower() in names
            else len(names)
        )
    )
    return out


async def rank(content, cv: dict, jd_text: str, showcase: list, ask):
    """(content ordered by the model's ranking, which orders were used). A list that
    is not exactly the existing IDs is ignored and the CV's own order stays. Roles
    stay by date, and the user's showcase projects still lead."""
    out = _cv_order(content, cv)
    bullets, lines = {}, []
    for role in out.tailored_experience:
        for b in role.bullets:
            key = f"B{len(bullets) + 1}"
            bullets[key] = id(b)
            lines.append(f"{key} ({role.company}): {b.text}")
    for project in out.selected_projects:
        for i, b in enumerate(project.bullets):
            key = f"B{len(bullets) + 1}"
            bullets[key] = (project.name, i)
            lines.append(f"{key} ({project.name}): {b}")
    projects = {f"P{n}": p.name for n, p in enumerate(out.selected_projects, 1)}
    lines += [f"{k}: project {name}" for k, name in projects.items()]
    try:
        answer = await ask(
            Ranking,
            RANK_SYSTEM,
            f"{fence('JOB DESCRIPTION', jd_text)}\n\nCV:\n" + "\n".join(lines),
            "rank",
        )
    except Exception as exc:  # the pack is finished: only its order is at stake
        print(f"[tailoring] ranking failed, CV order kept: {type(exc).__name__}: {exc}")
        answer = None
    used = {"bullets": "original", "projects": "original"}
    if answer and sorted(answer.bullet_ids) == sorted(bullets):
        used["bullets"] = "model"
        place = {bullets[k]: n for n, k in enumerate(answer.bullet_ids)}
        for role in out.tailored_experience:
            role.bullets.sort(key=lambda b: place[id(b)])
        for project in out.selected_projects:
            order = sorted(
                range(len(project.bullets)), key=lambda i: place[(project.name, i)]
            )
            project.bullets = [project.bullets[i] for i in order]
    if answer and sorted(answer.project_ids) == sorted(projects):
        used["projects"] = "model"
        names = [projects[k] for k in answer.project_ids]
        out.selected_projects.sort(key=lambda p: names.index(p.name))
    pinned = [str(s).split("@")[-1].strip().lower() for s in showcase or []]
    out.selected_projects.sort(
        key=lambda p: (
            pinned.index(p.name.strip().lower())
            if p.name.strip().lower() in pinned
            else len(pinned)
        )
    )
    return out, used
