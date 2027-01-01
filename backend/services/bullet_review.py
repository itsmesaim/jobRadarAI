"""Per-bullet review: trace each tailored bullet to the master CV bullet it came from
and flag what the rewrite added. Plain code, no model call."""

from __future__ import annotations

import re

from services import keyword_coverage as kc
from services.roles import originals_for
from services.cv_parser import cv_is_english
from services.language import looks_english
from services.apply_pack_backstops import _NUM, new_facts

_TOK = re.compile(r"[a-z0-9+#.]+")
_STOP = {
    "the",
    "and",
    "for",
    "with",
    "from",
    "that",
    "this",
    "into",
    "using",
    "of",
    "a",
    "to",
    "in",
    "by",
    "on",
    "an",
    "as",
    "at",
}
MIN_SOURCE_OVERLAP = 0.3


def _toks(text: str) -> set[str]:
    return {t.strip(".") for t in _TOK.findall((text or "").lower())} - _STOP - {""}


def _overlap(bullet: str, source: str) -> float:
    b, s = _toks(bullet), _toks(source)
    return len(b & s) / len(b) if b else 0.0


def _best_source(text: str, pool: list[str]) -> tuple[str | None, float]:
    best, score = None, 0.0
    for cand in pool:
        o = _overlap(text, cand)
        if o > score:
            best, score = cand, o
    return best, score


def _same_language(pool: list[str], cv: dict) -> bool:
    """False when the CV lines are in another language than the pack, which is English:
    then shared words say nothing about where a line came from. One job can be too short
    to tell, so the whole CV counts too."""
    return looks_english("\n".join(pool)) and cv_is_english(cv)


def review(roles, structured: dict, master_text: str, jd_terms: list[str]) -> dict:
    jobs = structured.get("experience", [])
    everything = [b for e in jobs for b in e.get("bullets") or [] if b]
    master_nums = set(_NUM.findall(master_text))
    out, verbatim, reworded, flagged = [], 0, 0, 0
    for role, job in zip(roles, originals_for(roles, jobs)):
        pool = [b for b in job.get("bullets") or [] if b] or everything
        for b in role.bullets:
            source, score = _best_source(b.text, pool)
            flags: list[str] = []
            if (not source or score < MIN_SOURCE_OVERLAP) and not _same_language(
                pool, structured
            ):
                source, status = None, "reworded"  # translated: no words to compare
            elif not source or score < MIN_SOURCE_OVERLAP:
                source, status = None, "unsourced"
                flags.append("no source: nothing like this in your CV")
            elif b.text.strip().lower() == source.strip().lower():
                status = "verbatim"
            else:
                status = "reworded"
                for hit in new_facts(
                    source,
                    b.text,
                    pack_vocab={
                        w.lower()
                        for w in re.findall(r"[A-Za-z][A-Za-z0-9.+#/_-]*", master_text)
                    },
                    pack_nums=set(_NUM.findall(source)),
                ):
                    flags.append(hit)
            if not b.has_real_metric and set(_NUM.findall(b.text)) - master_nums:
                flags.append("new number: not marked as a real metric")
            gained = [
                t
                for t in jd_terms
                if kc.term_in_text(t, b.text)
                and not (source and kc.term_in_text(t, source))
            ]
            shown = [t for t in jd_terms if kc.term_in_text(t, b.text)]
            verbatim += status == "verbatim"
            reworded += status == "reworded"
            flagged += bool(flags)
            out.append(
                {
                    "company": role.company,
                    "text": b.text,
                    "source": source,
                    "status": status,
                    "flags": flags,
                    "jd_terms": shown,
                    "jd_terms_gained": gained,
                }
            )
    return {
        "summary": {
            "total": len(out),
            "verbatim": verbatim,
            "reworded": reworded,
            "flagged": flagged,
        },
        "bullets": out,
    }


def enforce(roles, structured: dict):
    """Keep only bullets that trace to a real master CV line, one per source line.
    A role with two real bullets can show at most two. Returns (roles, dropped_texts).
    A role left with nothing falls back to its master bullets, word for word."""
    from services.apply_pack import (
        TailoredBullet,
    )  # late: apply_pack imports this module

    jobs = structured.get("experience", [])
    everything = [b for e in jobs for b in e.get("bullets") or [] if b]
    out, dropped = [], []
    for role, job in zip(roles, originals_for(roles, jobs)):
        pool = [b for b in job.get("bullets") or [] if b] or everything
        if role.bullets and not _same_language(pool, structured):
            out.append(role)  # translated: the claim check decides
            continue
        best: dict[str, tuple[float, int]] = (
            {}
        )  # source -> (score, index) of its best bullet
        scored = []
        for i, b in enumerate(role.bullets):
            src, score = _best_source(b.text, pool)
            scored.append((src, score))
            if src and score >= MIN_SOURCE_OVERLAP and score > best.get(src, (0, 0))[0]:
                best[src] = (score, i)
        keep = {i for _, i in best.values()}
        kept = [b for i, b in enumerate(role.bullets) if i in keep]
        dropped += [b.text for i, b in enumerate(role.bullets) if i not in keep]
        if not kept and pool:
            kept = [TailoredBullet(text=p, has_real_metric=True) for p in pool[:3]]
        out.append(role.model_copy(update={"bullets": kept or role.bullets}))
    return out, dropped
