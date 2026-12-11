"""Auto-fixes for the failures check_pack finds. Pure code, no model.

`autofix` handles what code can repair honestly: trim, strip, revert to the master CV line,
dedupe. Letter faults (clichés, length, an unnamed gap, a tool named in the body) cannot be
repaired by deleting words: those go to one letter retry in apply_pack (`_quality_gate`).
"""

from __future__ import annotations

import re

from services import bullet_review
from services import keyword_coverage as kc
from services.apply_pack_backstops import EM_DASH, EN_DASH, _DATE_EN
from services.pack_quality import (
    MAX_BULLETS_PER_ROLE,
    SUMMARY_MAX_WORDS,
    _GAP_STATEMENT,
    _INTERNAL,
)

EXPERIENCE_MIN_BULLETS = 3  # same floor as cv_latex_boilerplate.EXPERIENCE_BULLET_FLOOR
PROJECT_MIN_BULLETS = 4  # same floor as apply_pack.PROJECT_BULLET_FLOOR

# Faults only a rewritten letter can fix.
LETTER_FAULTS = (
    "cliche:",
    "letter length",
    "real gap missing",
    "gap statement in letter",
    "invented (letter)",
    "internal word in letter",
)


def letter_faults(fails: list[str]) -> list[str]:
    return [f for f in fails if f.startswith(LETTER_FAULTS)]


def cv_tells(fails: list[str]) -> list[str]:
    return [f for f in fails if f.startswith("ai tell (cv)")]


def _word(term: str) -> re.Pattern:
    return re.compile(r"(?<!\w)" + re.escape(term) + r"(?!\w)", re.I)


def _sentences(text: str) -> list[str]:
    return re.split(r"(?<=[.!?])\s+", text.strip())


def _drop_sentences(text: str, patterns: list[re.Pattern], fallback: str) -> str:
    keep = [s for s in _sentences(text) if not any(p.search(s) for p in patterns)]
    return " ".join(keep) or fallback or text


def _trim_summary(text: str) -> str:
    out: list[str] = []
    for s in _sentences(text):
        if len((" ".join(out + [s])).split()) > SUMMARY_MAX_WORDS and out:
            break
        out.append(s)
    words = " ".join(out).split()
    if len(words) > SUMMARY_MAX_WORDS:  # one very long sentence
        return " ".join(words[:SUMMARY_MAX_WORDS]).rstrip(",;:") + "."
    return " ".join(out)


def _plain_dashes(text: str) -> str:
    text = re.sub(r"\s*" + EM_DASH + r"\s*", ", ", text or "")

    def en(m: re.Match) -> str:
        ctx = text[max(0, m.start() - 3) : m.end() + 7]
        return m.group(0) if _DATE_EN.search(ctx) else "-"

    return re.sub(EN_DASH, en, text)


def _plain_words(note: str) -> str | None:
    """ "MASTER CV" becomes "your CV"; a note that still names another internal word is dropped."""
    note = re.sub(r"\b(?:the\s+)?master[ _-]?cv\b", "your CV", note, flags=re.I)
    return None if _INTERNAL.search(note) else note


def _group(cat, item):
    from services.apply_pack import SelectedSkillGroup

    return SelectedSkillGroup(category=cat, items=[item])


def autofix(content, fails: list[str], *, master_cv: str, structured: dict):
    """Return (fixed content, list of what was changed). Never adds a fact."""
    c = content.model_copy(deep=True)
    applied: list[str] = []
    by_company = {
        (e.get("company") or "").strip().lower(): [
            b for b in e.get("bullets") or [] if b
        ]
        for e in structured.get("experience", [])
    }
    all_master = [b for pool in by_company.values() for b in pool]
    bad_terms = [
        f.split(": ", 2)[-1].replace("new term: ", "").replace("new number: ", "")
        for f in fails
        if f.startswith("invented (cv):")
    ]
    bad_patterns = [_word(t) for t in bad_terms if t]
    internal_cv = any(f.startswith("internal word in cv") for f in fails)
    unflagged = [
        f.split(": ", 1)[1]
        for f in fails
        if f.startswith("unflagged number in bullet:")
    ]

    # summary: drop the sentence that names the bad term, then trim
    if bad_patterns or internal_cv:
        pats = bad_patterns + ([_INTERNAL] if internal_cv else [])
        new = _drop_sentences(c.tailored_summary, pats, "")
        if new != c.tailored_summary:
            applied.append("summary: removed a sentence naming something your CV lacks")
            c.tailored_summary = new
    if (
        any(f == "summary too long" for f in fails)
        or len(c.tailored_summary.split()) > SUMMARY_MAX_WORDS
    ):
        c.tailored_summary = _trim_summary(c.tailored_summary)
        applied.append("summary: trimmed to the length limit")

    def bad_bullet(text: str) -> bool:
        return (
            any(p.search(text) for p in bad_patterns)
            or (internal_cv and bool(_INTERNAL.search(text)))
            or any(text.startswith(u) for u in unflagged)
        )

    # experience bullets: back to the master CV line they came from. A bullet is only dropped
    # when the role stays at or above its minimum; otherwise the CV's own wording comes back.
    def unused_master(pool: list[str], used: list[str]) -> str | None:
        used_l = [u.strip().lower() for u in used]
        for cand in pool:
            if cand.strip().lower() not in used_l and not bad_bullet(cand):
                return cand
        return None

    for role in c.tailored_experience:
        pool = by_company.get(role.company.strip().lower()) or all_master
        minimum = min(EXPERIENCE_MIN_BULLETS, len(pool)) if pool else 0
        out, seen = [], set()
        for idx, b in enumerate(role.bullets):
            dup = b.text.strip().lower() in seen
            if not dup and not bad_bullet(b.text):
                out.append(b)
                seen.add(b.text.strip().lower())
                continue
            src, _ = bullet_review._best_source(b.text, pool)
            if src and not bad_bullet(src) and src.strip().lower() not in seen:
                out.append(type(b)(text=src, has_real_metric=True))
                seen.add(src.strip().lower())
                applied.append(f"{role.company}: bullet restored to your CV wording")
                continue
            left = len(role.bullets) - idx - 1
            if len(out) + left >= minimum:
                applied.append(f"{role.company}: bullet removed")
                continue
            alt = unused_master(
                pool, [x.text for x in out] + [x.text for x in role.bullets[idx + 1 :]]
            )
            if alt:
                out.append(type(b)(text=alt, has_real_metric=True))
                seen.add(alt.strip().lower())
                applied.append(f"{role.company}: bullet restored to your CV wording")
            else:
                out.append(
                    b
                )  # nothing safe to put back: keep it rather than go under the minimum
        role.bullets = out[:MAX_BULLETS_PER_ROLE]

    master_projects = {
        (p.get("name") or "").strip().lower(): [b for b in p.get("bullets") or [] if b]
        for p in structured.get("projects", [])
    }
    for p in c.selected_projects:
        pool = master_projects.get(p.name.strip().lower(), [])
        minimum = min(PROJECT_MIN_BULLETS, len(pool)) if pool else 0
        out = []
        for idx, b in enumerate(p.bullets):
            if not bad_bullet(b):
                out.append(b)
                continue
            src, _ = bullet_review._best_source(b, pool)
            if src and not bad_bullet(src):
                out.append(src)
                applied.append(f"{p.name}: project bullet restored to your CV wording")
            elif len(out) + len(p.bullets) - idx - 1 >= minimum:
                applied.append(f"{p.name}: project bullet removed")
            else:
                alt = unused_master(pool, out + p.bullets[idx + 1 :])
                out.append(alt or b)
                applied.append(f"{p.name}: project bullet restored to your CV wording")
        p.bullets = out

    # skills: nothing the master CV does not name
    for g in c.selected_skills:
        keep = [
            i
            for i in g.items
            if kc.clean_skill(i, master_cv)
            and not any(pt.search(i) for pt in bad_patterns)
        ]
        if len(keep) != len(g.items):
            applied.append(f"{g.category}: skill removed")
            g.items = keep
    c.selected_skills = [g for g in c.selected_skills if g.items]

    # exact JD spelling: skills items are respelled whole, prose only once (and never plural-only)
    for f in fails:
        if not f.startswith("spelling mismatch: "):
            continue
        variant, form = f[len("spelling mismatch: ") :].split(" -> ", 1)
        done = 0
        for g in c.selected_skills:
            new_items = []
            for i in g.items:
                n, k = kc.respell(i, variant, form)
                done += k
                new_items.append(n)
            g.items = list(dict.fromkeys(new_items))
        if not done:
            c.tailored_summary, done = kc.respell(
                c.tailored_summary, variant, form, once=True, allow_plural=False
            )
        for role in c.tailored_experience:
            for b in role.bullets:
                if not done:
                    b.text, done = kc.respell(
                        b.text, variant, form, once=True, allow_plural=False
                    )
        if done:
            applied.append(f"spelling: {variant} -> {form}")

    # reverse skill trace: real master skills named in the text go back into Skills
    master_items = [
        (g.get("category") or "Other", i)
        for g in structured.get("skills", [])
        for i in g.get("items", [])
    ]
    prose = "\n".join(
        [c.tailored_summary]
        + [b.text for r in c.tailored_experience for b in r.bullets]
        + [b for p in c.selected_projects for b in p.bullets]
    )
    shown = [i for g in c.selected_skills for i in g.items]
    for item in kc.traced_skill_misses(shown, [i for _, i in master_items], prose):
        cat = next(cat for cat, i in master_items if i == item)
        grp = next((g for g in c.selected_skills if g.category == cat), None)
        if grp:
            grp.items.append(item)
        else:
            c.selected_skills.append(
                type(c.selected_skills[0])(category=cat, items=[item])
                if c.selected_skills
                else _group(cat, item)
            )
        applied.append(f"skills: added {item} (named in your bullets)")

    # notes and fix lines the candidate reads
    c.honest_notes = [n for n in (_plain_words(x) for x in c.honest_notes) if n]
    c.ats_fixes = [n for n in (_plain_words(x) for x in c.ats_fixes) if n]

    if any(f.startswith("gap statement in letter") for f in fails):
        # The letter never admits a gap: drop those sentences (the gap stays in the private list).
        cl = c.cover_letter
        for field in ("strongest_match", "concrete_example", "why_this_job", "close"):
            text = getattr(cl, field) or ""
            kept = _drop_sentences(text, [_GAP_STATEMENT], "")
            if kept != text:
                setattr(cl, field, kept)
                applied.append(f"letter: removed a gap statement from {field}")

    if any(f.startswith("why_this_job") for f in fails):
        c.cover_letter.why_this_job = ""
        applied.append("letter: dropped a hook that was not from the posting")

    if any(f.startswith("dash:") for f in fails):
        c.tailored_summary = _plain_dashes(c.tailored_summary)
        for role in c.tailored_experience:
            for b in role.bullets:
                b.text = _plain_dashes(b.text)
        applied.append("dashes replaced")
    return c, applied
