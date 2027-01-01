"""Deterministic quality gate for a finished apply pack (CV + cover letter).

Pure code, no model. Used by the regression set (tests/test_pack_regression.py)
and by scripts/pack_eval.py to score live runs after a prompt or model change.
`check_pack` returns a list of failure codes; empty list means the pack passes.
"""

from __future__ import annotations

import re
from services.roles import match_roles
from services.tracing import trace

from services import keyword_coverage as kc
from services.ai_tells import find_tells
from services.language import looks_english
from services.apply_pack_backstops import (
    _NUM,
    GENERIC_ALIAS_WORDS,
    find_dashes,
    new_facts,
    vocab_of,
)

# Letter openers and filler a real reader skims past, plus the phrases the prompt bans.
CLICHES = (
    "i am writing to apply",
    "i am writing to express",
    "i am excited to apply",
    "i am thrilled",
    "passionate about",
    "team player",
    "great fit",
    "perfect fit",
    "dynamic environment",
    "fast-paced environment",
    "results-driven",
    "proven track record",
    "think outside the box",
    "hit the ground running",
    "aligns with",
    "aligns directly",
    "look forward to",
)


# Words from our own prompts and code. They must never reach the candidate.
_INTERNAL = re.compile(
    r"\b(master[ _-]?cv|master[ _]resume|keep[ _]terms|backstop\w*|humaniz\w*|drafter|"
    r"r[123]|ats[ _]critique|tailoring[ _]tips|honest[ _]notes|has[ _]real[ _]metric|"
    r"selected[ _]skills|gaps[ _]named|master_cv)\b",
    re.I,
)


# Words that admit a missing skill or experience. The letter must never use them: gaps go in
# the private "gaps and prep" list instead.
_GAP_STATEMENT = re.compile(
    r"\b(?:i\s+(?:have|had|ve)\s+not\b|i\s+haven'?t\b|i\s+(?:do|did)\s+not\b|i\s+don'?t\b|"
    r"i\s+have\s+no\b|i\s+am\s+new\s+to\b|i'?m\s+new\s+to\b|new\s+to\s+me\b|"
    r"no\s+(?:direct\s+|formal\s+|professional\s+|production\s+)?experience|"
    r"limited\s+(?:direct\s+|professional\s+)?experience|lack(?:s|ing)?\s+(?:of\s+)?experience|"
    r"never\s+(?:used|worked|built|shipped)|not\s+yet\b|yet\s+to\b|"
    r"experience\s+(?:with|in)\s+[\w./+#-]+(?:\s+[\w./+#-]+)?\s+is\s+(?:limited|thin|light)|"
    r"still\s+learning|currently\s+learning|working\s+toward|unfamiliar)",
    re.I,
)


def gap_statements(text: str) -> list[str]:
    """Phrases in the letter that admit a missing skill or experience."""
    return [m.group(0).lower() for m in _GAP_STATEMENT.finditer(text or "")]


def internal_words(text: str) -> list[str]:
    return sorted({m.group(0).lower() for m in _INTERNAL.finditer(text or "")})


def banned_phrases(text: str) -> list[str]:
    low = (text or "").lower()
    return [c for c in CLICHES if c in low]


_CICD = re.compile(r"\bCI\s*[-/]\s*CD\b", re.I)


SUMMARY_MAX_WORDS = 60
LETTER_MIN_WORDS, LETTER_MAX_WORDS = 90, 330
MAX_BULLETS_PER_ROLE = 6


def _words(text: str) -> int:
    return len(text.split())


@trace("apply_pack.quality_gate", "tool")
def check_pack(
    content,
    *,
    master_text: str,
    structured: dict,
    jd_text: str = "",
    company: str = "",
    title: str = "",
    wishes: str = "",
) -> list[str]:
    """`content` is an ApplyPackContent; `structured` the user's parsed master CV.
    `wishes`: what the user wrote about themselves (About me, the note for this letter).
    The letter may say it; it never proves a skill."""
    fails: list[str] = []
    cv = kc.cv_text_of(content)
    letter = kc.letter_text_of(content)

    # 1. Nothing invented: numbers and named tools must already exist in the master CV.
    # The CV text (summary, bullets, skills) and the letter body are checked against the
    # same known text. gaps_named (the private gaps and prep list) is the only place that may
    # name a tool the CV lacks, so it is left out of the check.
    cl = content.cover_letter
    body = "\n".join(
        [cl.strongest_match, cl.concrete_example, cl.why_this_job, cl.close]
    )
    # Allowed context: the master CV, the posting's own company and title, and generic words
    # the posting uses (interface for UI), never a tool name from it.
    generic = " ".join(sorted(vocab_of(jd_text) & GENERIC_ALIAS_WORDS))
    known = _CICD.sub("CI/CD", "\n".join([master_text, company, title, generic]))
    for where, text in (("cv", cv), ("letter", body)):
        if where == "letter":
            known += "\n" + wishes
        for hit in new_facts(known, _CICD.sub("CI/CD", text)):
            if hit != "new term: i":  # the pronoun, capitalised mid-sentence
                fails.append(f"invented ({where}): {hit}")

    # 1c. A skill the CV limits ("familiar", "coursework") is never called strong.
    for where, text in (("cv", cv), ("letter", body)):
        for sentence in kc.overclaims(text, master_text):
            fails.append(f"overclaim ({where}): {sentence}")

    # 0. The letter never admits a gap. Gaps live in the private gaps and prep list.
    for hit in gap_statements(body):
        fails.append(f"gap statement in letter: {hit}")

    # 1a. The strongest AI-writing tells (code only). Gap sentences are not scanned.
    for where, kind, snip in find_tells(
        summary=content.tailored_summary,
        roles=[[b.text for b in r.bullets] for r in content.tailored_experience],
        projects=[list(p.bullets) for p in content.selected_projects],
        letter_parts=[
            cl.strongest_match,
            cl.concrete_example,
            cl.why_this_job,
            cl.close,
        ],
    ):
        fails.append(f"ai tell ({where}): {kind}: {snip[:60]}")

    # 1b. Prompt-internal words never reach the candidate, in any field they can read.
    seen = {
        "cv": cv,
        "letter": body + "\n" + "\n".join(cl.gaps_named),
        "notes": "\n".join(content.honest_notes),
        "fixes": "\n".join(content.ats_fixes),
    }
    for where, text in seen.items():
        for w in internal_words(text):
            fails.append(f"internal word in {where}: {w}")

    # 2. Skills list only holds skills the master CV names (directly, by alias, or a concept
    # word its tools imply: CI/CD from GitHub Actions). Same rule as the skill stripper.
    for g in content.selected_skills:
        for item in g.items:
            if kc.clean_skill(item, master_text) != item:
                fails.append(f"skill not in master CV: {item}")

    # 3. A bullet flagged without a real metric must carry no number the master lacks.
    master_nums = set(_NUM.findall(master_text))
    for role in content.tailored_experience:
        if len(role.bullets) > MAX_BULLETS_PER_ROLE:
            fails.append(f"too many bullets: {role.company}")
        texts = [b.text.strip().lower() for b in role.bullets]
        if len(set(texts)) != len(texts):
            fails.append(f"duplicate bullets: {role.company}")
        for b in role.bullets:
            if not b.has_real_metric and set(_NUM.findall(b.text)) - master_nums:
                fails.append(f"unflagged number in bullet: {b.text[:50]}")

    # 4. Every real employer still appears.
    jobs = structured.get("experience", [])
    have = set(match_roles(content.tailored_experience, jobs))
    for j, e in enumerate(jobs):
        if e.get("company") and j not in have:
            fails.append(f"employer dropped: {e['company']}")

    # 5. House style: no dashes, no clichés, sane lengths.
    fails += [f"dash: {d}" for d in find_dashes((cv + "\n" + letter).splitlines())]
    fails += [f"cliche: {c}" for c in banned_phrases(letter)]
    if _words(content.tailored_summary) > SUMMARY_MAX_WORDS:
        fails.append("summary too long")
    n = _words(letter)
    if not LETTER_MIN_WORDS <= n <= LETTER_MAX_WORDS:
        fails.append(f"letter length {n} words")

    # 5b. The "why this job" line must come from the posting, not from flattery.
    why = content.cover_letter.why_this_job
    if why and jd_text and looks_english(jd_text):
        jd_words = set(re.findall(r"[a-z]{4,}", jd_text.lower()))
        words = [w for w in re.findall(r"[a-z]{6,}", why.lower())]
        stems = {w[:5] for w in jd_words}
        loose = [w for w in words if w[:5] not in stems]
        if words and len(loose) / len(words) > 0.5:
            fails.append("why_this_job not from the posting")

    # 6. Honest about gaps: a term the job wants and the CV lacks must be in the private
    # gaps and prep list (never in the letter, see 0).
    raw = list(content.ats_keywords_matched) + list(content.ats_keywords_missing)
    terms = kc.only_in_jd(raw, jd_text) if jd_text else kc.normalize_terms(raw)
    cov = kc.coverage(
        terms,
        cv_text=cv,
        letter_text=letter,
        master_text=master_text,
        groups=kc.alt_groups(raw),
    )
    if cov["true_gaps"] and not any(g.strip() for g in content.cover_letter.gaps_named):
        fails.append("real gap missing from gaps and prep")
    # Hard rule: a JD term your master CV has must be in the text. The coverage percent
    # is report-only (true gaps cap it, and a gap is honest).
    # Exact JD spelling: when your CV truly has a term, the shipped text uses the JD's own form.
    if jd_text:
        for variant, form in kc.spelling_mismatches(terms, jd_text, cv, master_text):
            fails.append(f"spelling mismatch: {variant} -> {form}")
    # Reverse skill trace: a skill named in a bullet or the summary belongs in Skills too.
    master_items = [i for g in structured.get("skills", []) for i in g.get("items", [])]
    shown_items = [i for g in content.selected_skills for i in g.items]
    prose = "\n".join(
        [content.tailored_summary]
        + [b.text for r in content.tailored_experience for b in r.bullets]
        + [b for p in content.selected_projects for b in p.bullets]
    )
    for item in kc.traced_skill_misses(shown_items, master_items, prose):
        fails.append(f"skill in bullets but not in Skills: {item}")
    if cov["missed_but_in_master"]:
        fails.append(f"missed but in master CV: {cov['missed_but_in_master']}")
    return fails
