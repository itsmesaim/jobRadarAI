"""
Apply pack, premium CV tailoring output (ATS keywords, XYZ bullets, LaTeX snippet).
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from services.tracing import trace
import json
import re
import time
from datetime import datetime, timezone
from typing import Literal

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field, field_validator

from config import settings
from services import (
    bullet_review,
    claim_check,
    cover_letter,
    jd_keywords,
    keyword_coverage,
)
from services.cv_parser import cv_is_english, flatten_skills, other_sections_text
from services import tailoring as tailoring_rules
from services import review
from services.limits import revise_rounds_allowed
from services.markets import spelling_rule
from services.apply_pack_backstops import _facts, validate_notes
from services.pack_fix import autofix, cv_tells, letter_faults, tidy
from services.pack_quality import check_pack
from services.roles import labels, match_roles, originals_for
from services.ai_usage import record_from_llm_response
from services.jd_extract import posting_company
from services.jd_text import fit_jd, is_incomplete_jd
from services.llm import get_rating_llm, structured_output_kwargs
from services.ai_models import pick_llm
from services.cv_latex_boilerplate import (
    _clean_bullet,
    _de_emdash,
    format_boilerplate_section,
    suggested_tex_filename,
)
from services.rating import (
    _build_constraints_block,
    _GENERIC_TOKENS,
    _TOKEN_RE,
    generate_job_brief,
)
from services.prompt_safety import fence
from services.skill_prompts import humanizer_system_prompt
from services.user_time import today_line
from services.language import CV_NOT_ENGLISH, POST_NOT_ENGLISH, looks_english
from services.user_time import user_local_time

MIN_APPLY_PACK_SCORE = 6
NO_SCORE_CONFIRM = (
    "LOW_SCORE_CONFIRM: No fit score, the post does not give enough information. "
    "Confirm to build anyway, or paste the full description and score it first."
)
# Soft gate: below this score needs confirm_low_score=True (user warned in UI).
# One structured call can sit on a slow/broken provider forever; fail loud instead.
# DeepSeek flash regularly spends ~110s on a structured draft; 120s was too tight.
_APPLY_PACK_LLM_TIMEOUT_S = 300.0


def _ap_log(msg: str) -> None:
    print(f"[apply_pack] {msg}", flush=True)


def _attribution_line(user: dict) -> str:
    name = user.get("name") or "you"
    local = user_local_time(user, datetime.now(timezone.utc))
    when = local.strftime("%Y-%m-%d %H:%M %Z")
    return f"Built by {settings.app_name.replace(' ', '')} ({settings.frontend_url.rstrip('/')}) for {name} on {when}"


# Rules that the text copied for another AI (rating.generate_job_brief) has too.
FACT_RULES = """- Never use an em dash (the long dash). Use a comma, a colon, or a normal hyphen. Em dashes read as AI-written.
- Never add a tail saying why, how, for whom or with what result unless MASTER CV says it. A short
  bullet that stops where the fact stops is correct.
- MASTER CV is the only source of truth. Never invent skills, tools, metrics, job titles, or projects.
- Do not add numbers (%, counts, latency, scale) unless they appear verbatim in MASTER CV bullets or summary."""
EXPERIENCE_RULE = """ONE entry per real MASTER CV experience role, `company` must exactly match a
  MASTER CV company, NEVER drop a role. At least 3 bullets per role where MASTER CV has 3+ real
  bullets to draw from for that specific role (more bullets for the most recent/relevant role,
  fewer than 3 only when MASTER CV genuinely has fewer than 3 bullets for that role, never pad or
  invent to hit a count). A short leadership/lead line near Education still counts as a role if it
  has its own company/context in MASTER CV, include it too, don't drop it for being brief."""
TAILORING_RULE = """- Tailoring is choosing and ordering. Keep each bullet's own wording. Change it only to use the
  posting's term for something that bullet already states; if there is no such term, return the
  bullet word for word. Put the most relevant bullets and projects first. One bullet rephrases one
  MASTER CV bullet."""
TENSE_RULE = """- Tense: write work from a job that has ended in the past tense. Present tense only for a role
  that runs to Present."""
LETTER_GAP_RULE = """THE LETTER NEVER MENTIONS
  A MISSING SKILL, TOOL OR EXPERIENCE: no "I have not used X", no "limited experience", no "though I
  am new to", no "yet", no admission of any kind. If the candidate lacks something, the letter
  simply does not bring it up and builds on what the candidate does have."""
PROJECT_COUNT_RULE = """pick 3-4 MASTER CV projects for this JD.
  Default 4-5 tailored bullets per project (MASTER CV may have 6-7, trim to the JD-relevant ones).
  If the project is a strong match for this JD (core stack or domain overlap), keep 5-6.
  If MASTER CV has fewer than 4 bullets for that project, return only those: never pad."""
PROJECT_TIER_RULE = """- Tier every candidate project Production (live/deployed, real or informal users) > Academic
      (coursework/dissertation, no live users) > Toy (small CRUD/tutorial builds). Prefer Production
      first. Use an Academic project only when it's the single best match for a specific JD
      requirement. Never lead with a Toy project."""
MISSING_TOOL_RULE = """if the JD names a tool the
  candidate lacks (e.g. JD wants Flask, MASTER CV only has FastAPI), NEVER write "I have FastAPI
  and Flask" or any phrasing that claims the missing tool directly, that is fabrication. Either
  name only the real tool (FastAPI), or use honest transferable-skill language ("FastAPI-based
  REST API work") without ever naming the tool the candidate doesn't have."""
SKILL_LIMIT_RULE = """Keep a limit MASTER CV
  puts on a skill, such as "(familiar)" or "(coursework)", and never call that skill strong, deep or
  advanced anywhere in the CV or the letter."""

# What a CV and a letter must follow: the same text for the step that writes the draft and
# the step that fixes it.
_WRITING_RULES = f"""
Rules:
{FACT_RULES}
- tailored_experience: {EXPERIENCE_RULE}
{TAILORING_RULE} Set has_real_metric True only when the bullet's number is in MASTER CV.
{TENSE_RULE}
- cover_letter: separate fields, each different content, a real hiring-manager letter, not a
  form. Lead with the match, prove it, close on this job's actual work. {LETTER_GAP_RULE} Gaps go only in
  gaps_named, which is a private list the candidate reads and the employer never sees.
    - {cover_letter.LENGTH_RULE}
    - strongest_match: 2-3 sentences, the single strongest unambiguous match, stated as fact, no
      "excited", no "aligns with"/"aligns directly".
    - concrete_example: 4-6 sentences. Map at least TWO distinct MASTER CV proof points to the JD's own
      wording when the posting has two themes (e.g. core stack AND a named product/process).
      Different substance from strongest_match, do not reuse the same accomplishment or the same
      sentence you already used elsewhere.
    - gaps_named: PRIVATE "gaps and prep" notes, never part of the letter. One entry per ESSENTIAL
      gap (same order as listed), each in the form "Gap: <the missing thing>. Prep: <one concrete
      step, or the closest real evidence to mention in an interview>". If there are zero Essential
      gaps, add one entry for the single Preferred gap the JD leans on hardest, or for any gap a
      TAILORING TIP names. Empty only when there is no such gap. Never claim the missing stack as
      a skill anywhere else.
    - why_this_job: one sentence naming a concrete responsibility or problem FROM THE POSTING and
      linking it to the candidate's real work. No flattery ("innovative", "inspiring culture"), no
      company facts that are not in the JD text. Empty string when the posting is too generic.
    - close: one sentence, specific, tied to this posting's actual work, never generic
      ("I look forward to hearing from you", "I look forward to discussing", "I'm confident I'd be
      a great fit" are all banned, that's the same generic pattern with different wording).
  FIT SCORE >= 8 leads with the single strongest technical match as fact; FIT SCORE 6-7 still
  leads with a real match first.
- honest_notes: 1-3 caveats (e.g. structural mismatch, thin JD). No invented positives.
- selected_projects: separately from tailored_experience, {PROJECT_COUNT_RULE}
  Same XYZ/X-Z rephrasing rule as above, using ONLY facts from that specific MASTER CV project:
    {PROJECT_TIER_RULE}
    - Match project diversity to what the JD actually values, if it asks for range across
      paradigms/stacks, don't default to several similar CRUD-flavored projects; surface
      genuinely different technical territory (real-time systems, ML-from-scratch, ops platforms)
      even if the keyword match is less literal.
    - If FIT SCORE < 7, lead with the single most directly relevant Production project rather
      than spreading emphasis evenly across several medium-fit ones.
    - `name` must exactly match a MASTER CV project name, never invent a project.
    - If SHOWCASE WORK is listed, those MASTER CV projects/roles MUST lead selected_projects
      (user's order) and stay visible in tailored_experience. Never drop a showcase item that
      exists in MASTER CV. Fill remaining slots with other JD-relevant MASTER CV projects.
- tailored_summary: HARD CEILING of 2-4 sentences, not a suggestion, rewrite the MASTER CV summary
  emphasizing what's relevant to this JD. Trim, reorder, and reframe, never add a claim that isn't
  already somewhere in MASTER CV (summary, experience, or projects). A longer summary is a failed
  draft even if every sentence is honest, cut it down to 2-4 before returning it. This is the field
  most likely to accidentally fabricate a tool name, because it's free text instead of a
  validated list like selected_skills, watch this specifically: {MISSING_TOOL_RULE} Before finalizing this
  field, re-check every named tool/tech word in it against Skills/Experience/Projects above, one
  at a time.
- selected_skills: for EACH MASTER CV skills category, use the EXACT category name shown under
  "Skills:" in MASTER CV above, copy it character for character, never invent a new category label
  (e.g. if MASTER CV shows "Cloud & DevOps", use that, not "Cloud Technologies" or "DevOps"). Trim
  `items` to the skills actually relevant to this JD, never invent a skill. {SKILL_LIMIT_RULE} A category with nothing
  relevant to this JD can be omitted entirely.

Write everything in English, also when the JD or MASTER CV is in another language: translate
its lines faithfully and leave names as they are.
Keep language concrete. Use only project names, companies, and stack from MASTER CV.

WORDING FOR THE CANDIDATE: everything you write that the candidate will read (honest_notes,
ats_fixes, issue reasons, summary, bullets, cover letter) calls their background "your CV".
Never write MASTER CV, MASTER_CV, KEEP_TERMS, backstop, humanizer, drafter, the tier names
R1, R2 or R3, or any field name.
""".strip()


DRAFT_SYSTEM_PROMPT = (
    """
You help a candidate tailor their application for ONE specific job using ONLY their MASTER CV.

Build tailored bullets and cover opener per the Rules below. A separate ATS screening pass
will check this draft against the JD afterward, so focus on producing the strongest honest
draft from MASTER CV, don't try to game keyword coverage yourself.
""".strip()
    + "\n\n"
    + _WRITING_RULES
)


ATS_CRITIQUE_SYSTEM_PROMPT = """
Write in English. When the JD or MASTER CV is in another language, a term in the draft matches
its translation.
You are an Applicant Tracking System (ATS) screener. You did NOT write the draft below, a
different pass did, so read it cold and try to reject it, exactly like a real ATS/recruiter
scan would. Do not assume the draft is already optimized.

- Extract important terms from the JD (tools, frameworks, certifications, role phrases). Use only
  terms that appear in the JD text itself, copied as the JD writes them. Never list a term that
  only the MASTER CV or the draft has. Split them into matched vs missing:
    * matched = the term is in the actual DRAFT text (summary, bullets, skills or cover letter).
    * missing = the term is not in the DRAFT text. A term that is in MASTER CV but not in the
      DRAFT is missing, never matched: raise it as an issue (tier R2, owner drafter, direction
      "add to a CV bullet or the skills list, MASTER CV supports it"). A term MASTER CV does not
      have is a real gap: list it as missing and do not raise a CV fix.
  JD keywords belong in CV bullets and the skills list. The cover letter uses a term only when it
  fits the sentence, so never raise an issue just because a JD term is absent from the letter.
- Before calling a missing term a real gap, re-read the FULL MASTER CV Experience, Projects, and
  Skills text yourself and confirm the term genuinely does not appear anywhere (including inside longer
  bullets, e.g. "AWS (EC2, S3)" satisfies "AWS", do not miss keywords buried in a longer phrase).
- Tier every keyword (Essential vs Desirable / Required vs Preferred) using the JD's OWN section
  headers exactly as written. Never infer or upgrade a tier from wording alone, if the JD lists a
  skill under "Desirable" or "Nice to have", it is Desirable, even if it sounds important.
- FALSE EQUIVALENCE CHECK on matched keywords: before listing a keyword as matched, confirm it
  actually satisfies the JD's requirement, not just a similar-sounding one. A CV term that sounds
  related but doesn't cover the JD ask (e.g. "mobile-first responsive web" ≠ "native mobile app
  development"; "LangSmith observability" ≠ "frontend observability tooling like Sentry/Lighthouse")
  must NOT be listed as matched, put it in missing instead.
- Specifically check for named AI/agent protocols or frameworks the JD calls out as core requirements
  (e.g. MCP / Model Context Protocol server experience). If MASTER CV only shows the candidate
  learning or building toward it (not shipped/production experience), list it as missing, do not
  treat "currently learning X" as equivalent to having X.
- ats_alignment_pct: 0-100 honest keyword alignment between the JD and the DRAFT text, not inflated.
- Cover letter check: the letter (strongest_match, concrete_example, why_this_job, close) must
  never mention a missing skill, tool or experience. If it does ("I have not used X", "limited
  experience with Y", "though I am new to Z"), that is an R1 issue for the drafter: remove the
  sentence. The gaps belong in gaps_named, the private gaps and prep list, which the employer
  never sees: if a real gap is missing from that list, that is an R2 issue for the drafter.
- issues: list every CONCRETE reason a real ATS/recruiter would reject or rank this draft low.
  Each issue MUST be a structured object with fields:
    tier: R1 | R2 | R3
    owner: drafter | humanizer | user
    reason: one-line problem
    evidence: short quote from draft or JD (or "n/a")
    direction: kind of fix, never new facts
  Tiers: R1 format/parser, R2 screen-out (knockouts, unsupported claims, missed real keywords),
  R3 recruiter smell / AI tells. Owners: drafter (structure/selection, and every unsupported
  claim: it removes or restores the claim), humanizer (wording only), user (needs a fact only
  the candidate can give).
  Only list issues that are actually fixable or worth flagging. Leave issues empty if the draft
  would already pass a real ATS screen cleanly.

WORDING FOR THE CANDIDATE: everything you write that the candidate will read (honest_notes,
ats_fixes, issue reasons, summary, bullets, cover letter) calls their background "your CV".
Never write MASTER CV, MASTER_CV, KEEP_TERMS, backstop, humanizer, drafter, the tier names
R1, R2 or R3, or any field name.
""".strip()


ATS_REVISION_SYSTEM_PROMPT = (
    """
You are fixing a CV draft that failed an ATS screening pass. You are given the original DRAFT,
MASTER CV, and a list of concrete ISSUES the ATS screen found. Fix ONLY what's listed, using
MASTER CV facts only, never invent anything to satisfy the ATS. Keep everything from the draft
that wasn't flagged.

For each issue, in order, add ONE line to ats_fixes describing what was changed and how, e.g.
"Missing 'Docker' (Essential): added to the deployment bullet." If an issue genuinely cannot
be fixed honestly from MASTER CV (the candidate really doesn't have it), write that plainly
instead, e.g. "Missing 'Terraform' (Essential): not in your CV, left as a real gap." Never fabricate a fix.

Never delete a real skill from the skills list to fix an issue: add evidence to a bullet instead.
The WRITING RULES below produced the original draft. Keep to them, just narrowly to resolve the
listed issues. Add a missing JD term to CV
bullets and the skills list only. Do not add JD keywords to the cover letter; change the letter
only when an issue names a letter problem (an unsupported claim, or a gap mentioned in it). A gap the
issues say is not noted goes in gaps_named only, never in the letter.

WRITING RULES
""".strip()
    + "\n"
    + _WRITING_RULES
)


class SelectedProject(BaseModel):
    name: str = Field(
        description="Must exactly match a MASTER CV project name, never invented"
    )
    bullets: list[str] = Field(
        description="4-5 tailored bullets (5-6 if this project strongly matches the JD), "
        "same XYZ/X-Z rules as experience bullets. Trim a long MASTER CV list; never pad "
        "a short one."
    )

    @field_validator("bullets", mode="before")
    @classmethod
    def _plain_bullets(cls, value):
        """Some models copy the job-bullet shape ({"text": ...}) here."""
        if not isinstance(value, list):
            return value
        return [b["text"] if isinstance(b, dict) and "text" in b else b for b in value]


class SelectedSkillGroup(BaseModel):
    category: str = Field(
        description="Must exactly match a MASTER CV skills category name"
    )
    items: list[str] = Field(
        description="Trimmed to skills from this category actually relevant to the JD, only "
        "real MASTER CV items, never invented, never a skill with no backing project/experience"
    )


class TailoredBullet(BaseModel):
    text: str = Field(
        description="One tailored XYZ/X-Z bullet, see system prompt rules"
    )
    has_real_metric: bool = Field(
        description="True only if the measured-by clause in `text` is an actual number/percentage/"
        "count/scale that appears verbatim in the specific MASTER CV bullet being rephrased. False "
        "if this bullet uses X/Z format with no measured-by clause. A measured-by clause on a "
        "bullet marked False gets stripped automatically, there's no upside to marking this True "
        "dishonestly."
    )


class TailoredRole(BaseModel):
    company: str = Field(
        description="Must exactly match a MASTER CV experience entry's company, never invented"
    )
    # Tells two jobs at one employer apart. Code overwrites both with the CV's own values.
    title: str = Field(default="", description="That entry's job title, copied exactly")
    start: str = Field(
        default="", description="That entry's start date, copied exactly"
    )
    bullets: list[TailoredBullet] = Field(
        min_length=1,
        description="Tailored bullets for THIS role specifically, at least 3 where MASTER CV has "
        "3+ real bullets for this role, fewer only when MASTER CV genuinely has fewer, never a "
        "pool shared across roles.",
    )


class CoverLetterParts(BaseModel):
    strongest_match: str = Field(
        description="Part 1: 2-3 sentences, strongest unambiguous match, stated as fact, no hedging"
    )
    concrete_example: str = Field(
        description="Part 2: 4-6 sentences mapping distinct MASTER CV proof points to JD wording"
    )
    gaps_named: list[str] = Field(
        description="PRIVATE gaps and prep notes, not part of the letter: one entry per Essential gap "
        "as 'Gap: ... Prep: ...'; if none, one entry for the JD-central Preferred gap. Shown only in "
        "the app, never printed in the letter or the PDF.",
    )
    why_this_job: str = Field(
        default="",
        description="One sentence on why THIS job: a concrete problem, product or responsibility "
        "named in the posting, tied to the candidate's real work. Only facts from the JD text, "
        "never company praise, funding news, culture claims or anything not in the posting. "
        "Empty if the posting names nothing concrete.",
    )
    close: str = Field(
        description="Part 4: specific close tied to the actual work discussed, never generic"
    )


class ApplyPackDraft(BaseModel):
    tailored_summary: str = Field(
        description="2-4 sentences, a trimmed/JD-relevant rewrite of the MASTER CV summary, only "
        "facts from MASTER CV, never a new claim not already in the summary or experience/projects"
    )
    tailored_experience: list[TailoredRole] = Field(
        min_length=1,
        description="ONE entry per real MASTER CV experience role, never omit a role, never pool "
        "bullets across roles.",
    )
    cover_letter: CoverLetterParts = Field(
        description="4-part cover letter, see system prompt"
    )
    honest_notes: list[str] = Field(
        default_factory=list, description="Caveats about fit or JD quality"
    )
    selected_projects: list[SelectedProject] = Field(
        description="3-4 MASTER CV projects chosen and tailored for this JD, see PROJECT SELECTION rules"
    )
    selected_skills: list[SelectedSkillGroup] = Field(
        description="MASTER CV skill categories trimmed to what's relevant for this JD, see "
        "SKILLS SELECTION rules"
    )


class ATSIssue(BaseModel):
    """Structured ATS finding (tier + owner are first-class, not text prefixes)."""

    tier: Literal["R1", "R2", "R3"] = Field(
        description="R1 format/parser, R2 screen-out, R3 recruiter smell / AI tells"
    )
    owner: Literal["drafter", "humanizer", "user"] = Field(
        description="drafter=structure/selection, humanizer=wording, user=needs a fact"
    )
    reason: str = Field(
        description="One-line reason this draft would be rejected or ranked low"
    )
    evidence: str = Field(
        default="n/a", description="Short quote from draft or JD, or n/a"
    )
    direction: str = Field(
        default="",
        description="Kind of fix only; never invent new content, numbers, or skills",
    )


class ATSCritique(BaseModel):
    ats_alignment_pct: int = Field(
        description="0-100 honest keyword alignment between the JD and the DRAFT text (not inflated)"
    )
    ats_keywords_matched: list[str] = Field(
        description=(
            "Tools, skills, named methods and certifications from the JD, copied as the JD writes them, "
            "that appear in the DRAFT text. Never a duty ('build dashboards') or the job title. "
            "A term only in MASTER CV is not matched. A term that does not fully satisfy the "
            "JD ask goes in missing instead."
        )
    )
    ats_keywords_missing: list[str] = Field(
        description="JD tools, skills, named methods and certifications (never duties or the job title; copied from the JD text) that are not in the DRAFT text. If MASTER CV has it, raise an R2 drafter issue too; if not, it is a real gap, do not fabricate"
    )
    issues: list[ATSIssue] = Field(
        default_factory=list,
        description=(
            "Structured ATS/recruiter issues with tier and owner fields. Empty only if the "
            "draft would already pass a real ATS screen cleanly."
        ),
    )


class ApplyPackRevision(ApplyPackDraft):
    ats_fixes: list[str] = Field(
        description=(
            "One line per issue from the ATS critique: what was changed and how, or, if it "
            'couldn\'t be fixed honestly from MASTER CV, that it "remains a gap".'
        )
    )


class ApplyPackCvOnly(BaseModel):
    """Partial regen: CV fields only, cover letter stays as-is."""

    tailored_summary: str
    tailored_experience: list[TailoredRole]
    selected_projects: list[SelectedProject]
    selected_skills: list[SelectedSkillGroup]
    honest_notes: list[str] = Field(default_factory=list)


class ApplyPackContent(BaseModel):
    """Final merged content used by format_apply_pack, assembled from the draft/critique/revision calls."""

    ats_alignment_pct: int
    ats_keywords_matched: list[str]
    ats_keywords_missing: list[str]
    tailored_summary: str = ""
    tailored_experience: list[TailoredRole]
    cover_letter: CoverLetterParts
    selected_projects: list[SelectedProject] = Field(default_factory=list)
    selected_skills: list[SelectedSkillGroup] = Field(default_factory=list)
    honest_notes: list[str] = Field(default_factory=list)
    ats_fixes: list[str] = Field(default_factory=list)


_PROPER_NOUN_RE = re.compile(r"\b[A-Z][A-Za-z0-9+.#]{2,}\b")


def _unbacked_summary_terms(summary: str, master_cv_text: str) -> list[str]:
    """Deterministic backstop: tailored_summary is free text, not validated against real
    MASTER CV facts the way selected_skills/selected_projects/tailored_experience are (each
    of those is checked against real names in assemble_tailored_tex). Flags any capitalized,
    tech-looking word in the summary that never appears anywhere in the full MASTER CV text,
    catching real fabrication (e.g. "FastAPI and Flask" when only FastAPI is real) without
    needing to parse natural language, real tool names the candidate has are always somewhere
    in MASTER CV verbatim (skills, experience, or project bullets).
    built entirely from real words (e.g. inventing a metric using real tool names), only a
    genuinely new tool/tech name, that's the specific failure mode this was written for.
    """
    if not (looks_english(summary) and looks_english(master_cv_text)):
        # A capital is no sign of a name in German, or next to a translation.
        known = {w.lower() for w in re.findall(r"[\w+#.]+", master_cv_text)}
        new = _facts(summary, names=False)[1] - known
        words = (w.rstrip(".") for w in re.findall(r"[\w+#.]+", summary))
        return list(dict.fromkeys(w for w in words if w.lower() in new))
    vocab = {w.lower() for w in _PROPER_NOUN_RE.findall(master_cv_text)}
    sentences = re.split(r"(?<=[.!?])\s+", summary.strip())
    unbacked = []
    for sentence in sentences:
        words = _PROPER_NOUN_RE.findall(sentence)
        for i, w in enumerate(words):
            if i == 0:
                continue  # sentence-initial capitalization isn't a proper-noun signal
            if w.lower() not in vocab and w not in unbacked:
                unbacked.append(w)
    return unbacked


def _ensure_matched_strength_skills_survive(
    selected_skills: list, matched_strengths: list, structured_skills: list
) -> list:
    """A skill the rating already credited as a matched strength (e.g. "Expert-level Git
    operations") shouldn't then get trimmed out of the tailored skills selection, that
    contradicts the rating's own judgment of what's relevant. Adds back any real MASTER CV
    skill whose full name is a token-subset of some matched_strengths sentence but missing
    from selected_skills, same token-overlap technique already used for rating gap-matching.
    """
    skill_entries = []  # (tokens, category, item)
    for g in structured_skills or []:
        if not isinstance(g, dict):
            continue
        category = g.get("category") or "Other"
        for item in g.get("items", []):
            tokens = set(_TOKEN_RE.findall(item.lower())) - _GENERIC_TOKENS
            if tokens:
                skill_entries.append((tokens, category, item))

    present = {item.strip().lower() for sg in selected_skills for item in sg.items}
    additions: dict[str, list[str]] = {}
    for strength in matched_strengths or []:
        strength_tokens = set(_TOKEN_RE.findall(strength.lower())) - _GENERIC_TOKENS
        for tokens, category, item in skill_entries:
            if item.strip().lower() in present or not tokens <= strength_tokens:
                continue
            additions.setdefault(category, []).append(item)
            present.add(item.strip().lower())

    if not additions:
        return selected_skills
    result = [
        SelectedSkillGroup(category=sg.category, items=list(sg.items))
        for sg in selected_skills
    ]
    by_category = {sg.category: sg for sg in result}
    for category, items in additions.items():
        if category in by_category:
            by_category[category].items.extend(items)
        else:
            new_group = SelectedSkillGroup(category=category, items=items)
            result.append(new_group)
            by_category[category] = new_group
    return result


def _restore_skills_for_terms(
    selected_skills: list, terms: list[str], structured_skills: list, cv_text: str
) -> list:
    """Put back a real master skill that is the only evidence of a JD term the CV text
    now lacks (GitHub Actions for CI/CD). A revise pass that trims "untraced" skills must
    not delete the evidence of a keyword. No model call, no new facts."""
    present = {i.strip().lower() for g in selected_skills for i in g.items}
    additions: dict[str, list[str]] = {}
    for term in terms:
        if keyword_coverage.term_in_text(term, cv_text):
            continue
        for g in structured_skills or []:
            if not isinstance(g, dict):
                continue
            for item in g.get("items", []):
                if (
                    item.strip().lower() not in present
                    and keyword_coverage.term_in_text(term, item)
                ):
                    additions.setdefault(g.get("category") or "Other", []).append(item)
                    present.add(item.strip().lower())
    if not additions:
        return selected_skills
    result = [
        SelectedSkillGroup(category=g.category, items=list(g.items))
        for g in selected_skills
    ]
    by_category = {g.category: g for g in result}
    for category, items in additions.items():
        if category in by_category:
            by_category[category].items.extend(items)
        else:
            group = SelectedSkillGroup(category=category, items=items)
            result.append(group)
            by_category[category] = group
    return result


# A requirement worded as a kind of thing, and the listed skills that satisfy it.
_REQUIREMENTS = {
    r"relational\s+(?:or\s+(?:a\s+)?document\s+)?database": "postgresql postgres mysql "
    "mariadb sqlite oracle|sql server",
    r"document\s+(?:or\s+(?:a\s+)?relational\s+)?database|nosql": "mongodb couchdb "
    "dynamodb firestore",
    r"(?:document|relational)\s+or\s+(?:a\s+)?(?:document|relational)\s+database": "postgresql "
    "postgres mysql mariadb sqlite mongodb couchdb dynamodb firestore oracle|sql server",
    r"automated testing|unit test": "pytest jest vitest junit mocha cypress playwright",
    r"\bci\b|ci/cd|continuous integration": "jenkins circleci|github actions|gitlab ci",
    r"retrieval augmented|\brag\b": "langchain llamaindex faiss pinecone chroma weaviate "
    "qdrant pgvector",
}


def protect_skills(
    selected: list, structured_skills: list, jd_text: str, terms: list[str]
) -> list:
    """Every skill the CV lists that answers the job is in the output, whatever the model
    chose. Only listed skills are ever added."""
    wanted = set()
    for pattern, names in _REQUIREMENTS.items():
        if re.search(pattern, jd_text or "", re.I):
            head, *rest = names.split("|")
            wanted.update(head.split(), rest)
    present = {i.strip().lower() for g in selected for i in g.items}
    result = [
        SelectedSkillGroup(category=g.category, items=list(g.items)) for g in selected
    ]
    by_category = {g.category: g for g in result}
    for group in structured_skills or []:
        if not isinstance(group, dict):
            continue
        for item in group.get("items", []):
            low = item.strip().lower()
            if low in present or not (
                low in wanted
                or keyword_coverage.skill_in_text(item, jd_text)
                or any(keyword_coverage.term_in_text(t, item) for t in terms)
            ):
                continue
            category = group.get("category") or "Other"
            if category not in by_category:
                by_category[category] = SelectedSkillGroup(category=category, items=[])
                result.append(by_category[category])
            by_category[category].items.append(item)
            present.add(low)
    return result


def cold(llm):
    """The same model at temperature 0, for extraction, scoring and checking."""
    copy = getattr(llm, "model_copy", None)
    return copy(update={"temperature": 0}) if copy else llm


def strip_unbacked_skills(
    selected_skills: list, master_text: str
) -> tuple[list, list[str]]:
    """Hard rule: a skill that the master CV does not name (directly or by a known alias)
    never ships. Returns (clean groups, removed items); empty groups are dropped."""
    kept, removed = [], []
    for g in selected_skills:
        items = []
        for item in g.items:
            clean = keyword_coverage.clean_skill(item, master_text)
            if clean is None:
                removed.append(item)
            else:
                items.append(clean)
        items = list(dict.fromkeys(items))  # "X" and "X (familiar)" become one
        if items:
            kept.append(SelectedSkillGroup(category=g.category, items=items))
    return kept, removed


def strip_unbacked_summary(
    summary: str, master_text: str, jd_text: str, fallback: str = ""
) -> tuple[str, list[str]]:
    """Drop summary sentences that name a tool the posting has and the master CV does not.
    Returns (summary, removed terms). If nothing is left, the master summary is used."""
    bad = [
        t
        for t in _unbacked_summary_terms(summary, master_text)
        if re.search(r"(?<!\w)" + re.escape(t) + r"(?!\w)", jd_text or "", re.I)
    ]
    if not bad:
        return summary, []
    sentences = re.split(r"(?<=[.!?])\s+", summary.strip())
    keep = [
        x
        for x in sentences
        if not any(re.search(r"(?<!\w)" + re.escape(t) + r"(?!\w)", x) for t in bad)
    ]
    return (" ".join(keep) or fallback or summary), bad


PROJECT_BULLET_FLOOR = 4
PROJECT_BULLET_DEFAULT_CAP = 5
PROJECT_BULLET_STRONG_CAP = 6
# PROJECT_BULLET_STRONG_CAP if real strong matches stay at 4 bullets.
_PROJECT_STRONG_MATCH = 0.18


def _project_match_score(project: dict, jd_text: str) -> float:
    blob = " ".join(
        [
            project.get("name") or "",
            project.get("description") or "",
            " ".join(project.get("tech") or []),
            " ".join(project.get("bullets") or []),
        ]
    ).lower()
    proj_tokens = set(_TOKEN_RE.findall(blob)) - _GENERIC_TOKENS
    jd_tokens = set(_TOKEN_RE.findall((jd_text or "").lower())) - _GENERIC_TOKENS
    if not proj_tokens or not jd_tokens:
        return 0.0
    return len(proj_tokens & jd_tokens) / len(proj_tokens)


def _tokens(text: str) -> set[str]:
    return set(_TOKEN_RE.findall((text or "").lower())) - _GENERIC_TOKENS


def _bullet_covered(candidate: str, existing: list[str]) -> bool:
    ct = _tokens(candidate)
    if not ct:
        return False
    need = max(1, -(-len(ct) // 2))
    return any(len(ct & _tokens(e)) >= need for e in existing)


def _fit_project_bullets(project: dict, selected: list[str], jd_text: str) -> list[str]:
    """Trim a long MASTER CV list to 4-5 (6 if strong JD match). A short one gets
    leftover master bullets only, never a line built from anything else."""
    out = [b.strip() for b in selected if b and str(b).strip()]
    master = [b.strip() for b in (project.get("bullets") or []) if b and str(b).strip()]
    cap = (
        PROJECT_BULLET_STRONG_CAP
        if _project_match_score(project, jd_text) >= _PROJECT_STRONG_MATCH
        else PROJECT_BULLET_DEFAULT_CAP
    )
    out = out[:cap]
    for b in master:
        if len(out) >= PROJECT_BULLET_FLOOR:
            break
        if not _bullet_covered(b, out):
            out.append(b)
    return out[:cap]


def _lead_with_showcase(
    selected: list, showcase: list[str], structured_projects: list
) -> list:
    """User-picked flagship names go first when they exist on the MASTER CV."""
    if not showcase:
        return selected
    real_names = {
        (p.get("name") or "").strip().lower()
        for p in structured_projects or []
        if p.get("name")
    }
    by_name = {(sp.name or "").strip().lower(): sp for sp in selected}
    led = []
    seen = set()
    for raw in showcase:
        key = (raw or "").strip().lower()
        if "@" in key:
            key = key.split("@")[-1].strip()
        if key in seen:
            continue
        if key in by_name:
            led.append(by_name[key])
            seen.add(key)
        elif key not in real_names:
            continue
    for sp in selected:
        k = (sp.name or "").strip().lower()
        if k not in seen:
            led.append(sp)
            seen.add(k)
    return led


def _fit_selected_projects(
    selected: list, structured_projects: list, jd_text: str
) -> list:
    by_name = {
        (p.get("name") or "").strip().lower(): p
        for p in structured_projects or []
        if p.get("name")
    }
    fitted = []
    for sp in selected:
        real = by_name.get((sp.name or "").strip().lower())
        if not real:
            fitted.append(sp)
            continue
        bullets = _fit_project_bullets(real, list(sp.bullets or []), jd_text)
        fitted.append(sp.model_copy(update={"bullets": bullets}))
    return fitted


def _format_skills_by_category(skills: list) -> str:
    """Renders skills grouped under their real category names so the model can copy
    them verbatim into selected_skills.category, instead of inventing its own taxonomy
    (a flattened comma list gives it no category names to copy from at all)."""
    if not skills:
        return "  (none listed)"
    if isinstance(skills[0], dict):
        return "\n".join(
            f"  {g.get('category', 'Other')}: " + ", ".join(g.get("items", []))
            for g in skills
            if g.get("items")
        )
    # Legacy flat-list shape, CVs parsed before categorization was added.
    return "  " + ", ".join(skills)


def cv_proof(user: dict, job: dict | None = None) -> str:
    """The master CV without what the user only wants or says they lack: no About me, no
    preferences, and only skill notes that say they have done it. What a skill is checked
    against."""
    notes = user.get("skill_overrides") or {}
    had = {
        k: v for k, v in notes.items() if keyword_coverage.shows_experience(str(v), k)
    }
    facts = {**user, "about_me": "", "skill_overrides": had}
    return _format_master_cv(facts, job, preferences=False)


def _format_master_cv(
    user: dict, job: dict | None = None, *, preferences: bool = True
) -> str:
    """Human-readable master CV, source of truth for tailoring (not marketing copy)."""
    cv = user.get("cv", {})
    structured = cv.get("structured", {}) or {}
    overrides = user.get("skill_overrides", {}) or {}

    experience_lines = []
    for exp in structured.get("experience", []):
        bullets = "\n".join(f"    - {b}" for b in exp.get("bullets", []))
        # No title or dates on the CV: say nothing, never print "None @ ..." (the model copies it)
        head = " @ ".join(str(x) for x in (exp.get("title"), exp.get("company")) if x)
        span = (
            f" ({exp.get('start') or '?'} - {exp.get('end') or 'Present'})"
            if exp.get("start") or exp.get("end")
            else ""
        )
        if exp.get("kind") == "leadership":
            span += " [leadership role, not a job]"
        experience_lines.append(f"  {head}{span}\n{bullets}")
    experience_text = "\n\n".join(experience_lines) or "  (none listed)"

    project_lines = []
    for p in structured.get("projects", []):
        bullets = "\n".join(f"    - {b}" for b in p.get("bullets", []))
        tech = ", ".join(p.get("tech", []))
        project_lines.append(
            f"  {p.get('name')} [{tech}]\n  {p.get('description', '')}\n{bullets}"
        )
    projects_text = "\n\n".join(project_lines) or "  (none listed)"

    education_lines = []
    for edu in structured.get("education", []):
        grade = edu.get("grade")
        grade_part = f", {grade}" if grade else ""
        education_lines.append(
            f"  {edu.get('degree')}, {edu.get('institution')} "
            f"({edu.get('start')} - {edu.get('end')}{grade_part})"
            + (f"\n  Dissertation: {d}" if (d := edu.get("dissertation")) else "")
        )
    education_text = "\n".join(education_lines) or "  (none listed)"

    certs = structured.get("certifications") or []
    certs_text = "\n".join(f"  - {c}" for c in certs) if certs else "  (none listed)"
    langs = structured.get("languages") or []
    langs_text = ", ".join(langs) if langs else "(none listed)"

    overrides_text = (
        "\n".join(f"  {k}: {v}" for k, v in overrides.items())
        if overrides
        else "  (none)"
    )

    return f"""
MASTER CV, SOURCE OF TRUTH (tailor ONLY from this; do not invent facts)
{"=" * 42}
Name:     {structured.get("name", "")}
Summary:  {structured.get("summary", "")}
Skills:
{_format_skills_by_category(structured.get("skills", []))}

ABOUT ME:
  {user.get("about_me", "").strip() or "(not set)"}

KNOWLEDGE OVERRIDES:
{overrides_text}

CONSTRAINTS:
{_build_constraints_block(user, job) if preferences else "  (none)"}

EXPERIENCE:
{experience_text}

PROJECTS:
{projects_text}

EDUCATION:
{education_text}

CERTIFICATIONS:
{certs_text}

LANGUAGES:
  {langs_text}

OTHER SECTIONS:
{other_sections_text(structured) or "  (none listed)"}
{"=" * 42}
""".strip()


def _cv_context(user: dict, job: dict | None = None) -> str:
    cv = user.get("cv", {})
    structured = cv.get("structured", {}) or {}
    overrides = user.get("skill_overrides", {}) or {}
    payload = {
        "name": structured.get("name"),
        "summary": structured.get("summary"),
        "skills": structured.get("skills", []),
        "experience": structured.get("experience", []),
        "projects": structured.get("projects", []),
        "education": structured.get("education", []),
        "certifications": structured.get("certifications", []),
        "languages": structured.get("languages", []),
        "other_sections": structured.get("other_sections", []),
        "about_me": user.get("about_me", ""),
        "skill_overrides": overrides,
        "constraints": _build_constraints_block(user, job),
    }
    return json.dumps(payload, indent=2)[:12000]


def _strip_emdashes(value):
    if isinstance(value, str):
        return _de_emdash(value)
    if isinstance(value, list):
        return [_strip_emdashes(v) for v in value]
    if isinstance(value, dict):
        return {k: _strip_emdashes(v) for k, v in value.items()}
    return value


def _draft_dump(draft: ApplyPackDraft) -> str:
    """Plain-text dump of a draft for the independent ATS pass to read cold."""
    roles = []
    for r in draft.tailored_experience:
        bullets = "\n".join(f"    - {b.text}" for b in r.bullets)
        roles.append(f"  {r.company} {r.title}".rstrip() + f":\n{bullets}")
    projects = []
    for p in draft.selected_projects:
        bullets = "\n".join(f"    - {b}" for b in p.bullets)
        projects.append(f"  {p.name}:\n{bullets}")
    skills = (
        "\n".join(
            f"  {g.category}: {', '.join(g.items)}" for g in draft.selected_skills
        )
        or "  (none)"
    )
    cl = draft.cover_letter
    notes = "\n".join(f"- {n}" for n in draft.honest_notes) or "(none)"
    return f"""
TAILORED SUMMARY:
{draft.tailored_summary}

TAILORED EXPERIENCE:
{chr(10).join(roles) or "  (none)"}

SELECTED PROJECTS:
{chr(10).join(projects) or "  (none)"}

SELECTED SKILLS:
{skills}

COVER LETTER (what the employer reads):
  {cl.strongest_match}
  {cl.concrete_example}
  {cl.why_this_job}
  {cl.close}

GAPS AND PREP (private, never in the letter):
{chr(10).join(f"  {g}" for g in cl.gaps_named) or "  (none)"}

HONEST NOTES:
{notes}
""".strip()


def format_apply_pack(
    job: dict, rating: dict, content: ApplyPackContent, user: dict
) -> str:
    matched = content.ats_keywords_matched or []
    missing = content.ats_keywords_missing or []
    notes = content.honest_notes or []

    lines = [
        f"APPLY PACK, {settings.app_name} Pro",
        _attribution_line(user),
        "=" * 42,
        f"ROLE:     {job.get('title', 'Unknown')}",
        f"COMPANY:  {job.get('company', 'Unknown')}",
        f"URL:      {job.get('url', 'N/A')}",
        f"FIT:      {rating.get('score') or 'N/A'}/10",
        "",
        f"KEYWORD COVERAGE: {content.ats_alignment_pct}% of the job's key terms appear in your CV or letter below",
        "",
        "KEYWORDS ALREADY IN YOUR CV (keep visible):",
    ]
    (
        lines.extend(f"  • {k}" for k in matched)
        if matched
        else lines.append("  (none identified)")
    )
    lines += [
        "",
        "JD KEYWORDS YOU LACK (do not fabricate):",
    ]
    (
        lines.extend(f"  • {k}" for k in missing)
        if missing
        else lines.append("  (none, strong overlap)")
    )
    lines += [
        "",
        "TAILORED EXPERIENCE (rephrase MASTER CV only, drop any line with facts not in MASTER CV):",
    ]
    jobs = ((user.get("cv") or {}).get("structured") or {}).get("experience") or []
    for role, name, real in zip(
        content.tailored_experience,
        labels(content.tailored_experience),
        originals_for(content.tailored_experience, jobs),
    ):
        own = (real or {}).get("bullets") or []
        lines.append(f"  {name}:")
        lines.extend(f"    • {_clean_bullet(b, own)}" for b in role.bullets)
    cl = content.cover_letter
    lines += [
        "",
        "COVER LETTER:",
        *[f"  {p}" for p in cover_letter.paragraphs(cl)],
        "",
    ]
    prep = cover_letter.gaps_and_prep(cl)
    if prep:
        lines += ["GAPS AND PREP (only you see this, it is not in the letter):"]
        lines.extend(f"  • {g}" for g in prep)
        lines.append("")

    ats_fixes = content.ats_fixes or []
    if ats_fixes:
        lines += ["ATS SCREENING (what would've gotten this rejected, and the fix):"]
        lines.extend(f"  • {f}" for f in ats_fixes)
        lines.append("")

    if notes:
        lines += ["HONEST NOTES:"]
        lines.extend(f"  • {n}" for n in notes)
        lines.append("")

    lines += [
        "=" * 42,
    ]
    return "\n".join(lines)


def build_one_shot_instructions(user: dict, job: dict, rating: dict) -> str:
    filename = suggested_tex_filename(user, job)
    _title_oneline = (job.get("title") or "").replace("\n", " ").replace("\r", " ")
    _company_oneline = (job.get("company") or "").replace("\n", " ").replace("\r", " ")
    score = rating.get("score")
    score_anchor_note = (
        f"FIT SCORE is {score}/10, below 7, so lead Key Projects with the single most directly "
        "relevant Production-tier project rather than spreading emphasis evenly across several."
        if isinstance(score, (int, float)) and score < 7
        else f"FIT SCORE is {score}/10." if score is not None else ""
    )
    return f"""
══════════════════════════════════════════════════════════════
ONE-SHOT PROMPT, paste this ENTIRE document into ChatGPT / Claude / Grok
══════════════════════════════════════════════════════════════
{_attribution_line(user)}

You are an expert CV writer and LaTeX author. Produce tailored application content,
then a complete compilable CV .tex file.

STRICT RULES:
- MASTER CV (below) is the ONLY source of truth. Do not invent skills, tools, metrics, or roles.
- Do not add numbers (%, counts, scale, latency) unless they appear in MASTER CV bullets or summary.
- Rephrase and reorder EXISTING experience/project bullets, do not create new jobs or projects.
- Do NOT write a fit assessment, preamble, commentary, or closing notes ("let me know", "production-ready", etc.).
- Do NOT omit Education, copy every entry from MASTER CV (degree, institution, dates, grade).
- The GAPS list and APPLY PACK "JD keywords you lack" were generated by an earlier automated pass,
  do not take them on faith. Before treating anything as a gap, re-read MASTER CV Experience,
  Projects, and Skills yourself; if the term is actually present (including inside a longer bullet,
  e.g. "AWS (EC2, S3)" covers "AWS"), drop it from the gap list instead of repeating the error.
- When discussing any gap's severity, use the JD's own section headers (Essential/Required vs
  Desirable/Preferred/Nice-to-have) exactly as written, never infer or upgrade severity from tone.
- If the JD names a specific AI/agent protocol or framework as a core requirement (e.g. MCP / Model
  Context Protocol server experience) and MASTER CV only shows the candidate learning or building
  toward it rather than shipped/production experience, that IS a real gap, call it out, don't skip it.
- Google XYZ format (Accomplished [X] as measured by [Y], by doing [Z]) applies only to bullets where
  a real metric for that specific accomplishment exists in MASTER CV. Where no real metric exists,
  write X/Z instead (Accomplished [X] by doing [Z], no measured-by clause), never invent a Y just to
  fill the format.
- ONE bullet = ONE accomplishment. Each bullet must rephrase a SINGLE existing MASTER CV bullet. Never
  merge two unrelated MASTER CV bullets into one sentence with an invented "by doing" / "through" link
  between them (e.g. do not connect an LLM-integration bullet to an unrelated WordPress-maintenance
  bullet as if one caused the other). If both are worth including, write two separate bullets.
- Apply the same rephrasing treatment to every bullet, do not rephrase some into XYZ/X-Z format and
  leave others as an unrephrased, verbatim copy of the MASTER CV line.
- Use LATEX BOILERPLATE (below) as the structural template, keep preamble and packages unchanged.

Use JOB BRIEF / JD only for emphasis and keyword ordering, not to invent experience.

PART 1, OUTPUT EXACTLY THESE MARKDOWN HEADINGS (no text before ## Professional Summary):

## Professional Summary
(max 3 lines, grounded in MASTER CV)

## Experience
(4-6 bullets, derived ONLY from MASTER CV experience and projects. Use Google XYZ format
 (Accomplished [X] as measured by [Y], by doing [Z]) only where MASTER CV has a real metric
 for that bullet; otherwise use X/Z format (Accomplished [X] by doing [Z]) with no invented Y.)

## Education
(ALL entries from MASTER CV)

## Skills
(Reorder MASTER CV skills for this JD; group for ATS; no new skills)

## Cover Note
(start from COVER LETTER in the APPLY PACK section; never mention a gap. {cover_letter.LENGTH_RULE})

PART 2, AFTER Part 1, output exactly one more heading:

## Complete LaTeX CV
Output ONE fenced ```latex code block with a FULL compilable document:
- Start from LATEX BOILERPLATE below, same \\documentclass, packages, geometry, section order.
- Replace Summary, Technical Skills, Professional Experience, and Education using Part 1 content
  and MASTER CV facts only.
- KEY PROJECTS SELECTION, pick from MASTER CV projects using these rules, in order:
    1. Tier every candidate project Production (live/deployed, real or informal users) > Academic
       (coursework/dissertation, no live users) > Toy (small CRUD/tutorial builds). Always prefer
       Production. Use an Academic project only when it's the single best match for a specific JD
       requirement. Never lead with a Toy project.
    2. Never bundle multiple unrelated small projects into one bullet (e.g. "three REST APIs: X, Y,
       Z" reads as padding regardless of how true it is), give each real bullets, or drop the set
       in favor of a stronger single project.
    3. Match project diversity to what the JD actually values. If it explicitly asks for range
       across paradigms/stacks, do not submit several similar CRUD-flavored variants, surface
       genuinely different technical territory (real-time/server-authoritative systems, ML-from-
       scratch, multi-domain ops platforms) even if the keyword match is less literal.
    4. Cap at 3-4 projects, minimum 3 bullets each. Never include a project with only 1 bullet, if
       it can't support 3 real bullets from MASTER CV, replace it with a stronger project rather
       than padding it with filler.
    5. {score_anchor_note}
- Tailor bullet order and keyword emphasis for this role ({_title_oneline} @ {_company_oneline}).
- Escape LaTeX specials: % → \\%, & → \\&, _ → \\_ (outside \\texttt{{}}).
- Suggested filename: {filename}
- Must compile with xelatex without errors.

If your environment can write files: save as {filename}, run xelatex twice, and report the .tex and .pdf paths.
If not (most chat UIs): the ```latex block alone is enough, user pastes into Overleaf and Recompile.
No commentary after the code block.
""".strip()


# Rotating status lines shown to the user while each real generation step runs,
# keyed by the stage name yielded from generate_apply_pack_stream below.
STAGE_FLAVOR = {
    "gathering": [
        "Reading your rating, CV, and the job description...",
    ],
    "drafting": [
        "Reading your CV against this job...",
        "Writing tailored bullets...",
    ],
    "screening": [
        "Running an independent ATS scan...",
        "Checking keyword coverage...",
    ],
    "revising": [
        "Fixing what the ATS scan flagged...",
    ],
    "humanize": [
        "Smoothing the tone so it reads human...",
    ],
    "brief": [
        "Writing your fit brief...",
        "Weighing strengths against gaps...",
    ],
    "packaging": [
        "Packaging everything up...",
        "Almost there...",
    ],
}


async def _quality_gate(
    content,
    *,
    master_cv,
    structured_cv,
    jd_text,
    job,
    llm,
    kwargs,
    usage_kwargs,
    context,
    proof="",
    wishes="",
    spelling="",
):
    """Every pack passes check_pack before it ships. Auto-fix what code can fix, then at
    most ONE letter retry for what only a rewrite can fix, then ship the version with the
    fewest remaining faults. Never raises, never shows the user an error."""
    info = {"before": [], "after": [], "retries": 0, "fixed": []}
    try:
        kw = dict(
            master_text=proof or master_cv,
            wishes=wishes,
            structured=structured_cv,
            jd_text=jd_text,
            company=job.get("company") or "",
            title=job.get("title") or "",
        )
        fails = check_pack(content, **kw)
        info["before"] = list(fails)
        if not fails:
            return content, info
        best, applied = autofix(
            content, fails, master_cv=proof or master_cv, structured=structured_cv
        )
        info["fixed"] = applied
        best_fails = check_pack(best, **kw)
        faults = letter_faults(best_fails)
        tells = cv_tells(best_fails)
        if tells:
            # CV wording tells: the one retry is a wording pass over summary, bullets and
            # letter, checked field by field like the humanizer. Never a second retry.
            info["retries"] = 1
            _ap_log(f"quality gate: one wording retry for {tells[:4]} {faults[:3]}")
            from services.apply_pack_graph import _HumanizerPass
            from services.apply_pack_backstops import humanizer_field_failures

            cur = ApplyPackDraft(
                tailored_summary=best.tailored_summary,
                tailored_experience=best.tailored_experience,
                cover_letter=best.cover_letter,
                selected_projects=best.selected_projects,
                selected_skills=best.selected_skills,
            )
            pre = {
                "tailored_summary": cur.tailored_summary,
                "tailored_experience": [
                    r.model_dump() for r in cur.tailored_experience
                ],
                "cover_letter": cur.cover_letter.model_dump(),
                "selected_projects": [p.model_dump() for p in cur.selected_projects],
            }
            keep = list(best.ats_keywords_matched)
            try:
                pass_ = await _run_structured(
                    llm.with_structured_output(
                        _HumanizerPass,
                        include_raw=True,
                        method="function_calling",
                        **kwargs,
                    ),
                    [
                        SystemMessage(content=humanizer_system_prompt()),
                        HumanMessage(
                            content=f"{fence('MASTER_CV', master_cv)}\n\n{fence('DRAFT', _draft_dump(cur))}\n\n"
                            f"{spelling}\n"
                            "FIX THESE FAULTS (wording only, no new facts):\n"
                            + "\n".join(f"- {f}" for f in [*tells, *faults])
                            + "\n\nKEEP_TERMS (keep exactly as written):\n"
                            + "\n".join(f"- {t}" for t in keep)
                            + "\n\nReturn the summary, experience, projects and cover letter. "
                            "Vary bullet length and opening words. Say 'your CV', never 'MASTER CV'."
                        ),
                    ],
                    step="quality_retry",
                    **usage_kwargs,
                )
            except Exception as exc:
                _ap_log(f"quality wording retry failed: {exc}")
                pass_ = None
            if pass_:
                after = {
                    "tailored_summary": pass_.tailored_summary,
                    "tailored_experience": [
                        r.model_dump() for r in pass_.tailored_experience
                    ],
                    "cover_letter": pass_.cover_letter.model_dump(),
                    "selected_projects": [
                        p.model_dump() for p in pass_.selected_projects
                    ],
                }
                bad = humanizer_field_failures(pre, after, keep)
                cand = best.model_copy(deep=True)
                if "summary" not in bad:
                    cand.tailored_summary = pass_.tailored_summary
                new_roles = originals_for(
                    cand.tailored_experience, pass_.tailored_experience
                )
                cand.tailored_experience = [
                    (
                        r.model_copy(update={"bullets": new.bullets})
                        if new and f"exp:{r.company}" not in bad and "exp:*" not in bad
                        else r
                    )
                    for r, new in zip(cand.tailored_experience, new_roles)
                ]
                by_pr = {p.name: p for p in pass_.selected_projects}
                cand.selected_projects = [
                    (
                        p.model_copy(update={"bullets": by_pr[p.name].bullets})
                        if f"proj:{p.name}" not in bad and p.name in by_pr
                        else p
                    )
                    for p in cand.selected_projects
                ]
                if "cover" not in bad:
                    cand.cover_letter = pass_.cover_letter
                cand_fails = check_pack(cand, **kw)
                if len(cand_fails) < len(best_fails):
                    best, best_fails = cand, cand_fails
            info["after"] = list(best_fails)
            return best, info
        if faults:
            info["retries"] = 1
            _ap_log(f"quality gate: one letter retry for {faults}")
            cl = best.cover_letter
            named = [
                f.split("new term: ", 1)[1]
                for f in faults
                if "invented (letter): new term: " in f
            ]
            cover_llm = llm.with_structured_output(
                CoverLetterParts, include_raw=True, method="function_calling", **kwargs
            )
            try:
                retry = await _run_structured(
                    cover_llm,
                    [
                        SystemMessage(content=DRAFT_SYSTEM_PROMPT),
                        HumanMessage(
                            content=f"{context}\n\nCURRENT LETTER:\n"
                            + "\n".join(
                                [
                                    cl.strongest_match,
                                    cl.concrete_example,
                                    cl.why_this_job,
                                    cl.close,
                                ]
                            )
                            + "\n\nRewrite cover_letter fields only. Same honesty rules. Fix these faults: "
                            + "; ".join(faults)
                            + ". The letter must name no tool, language or product that the "
                            "candidate's CV lacks, and must not mention any missing skill or "
                            "experience. Keep gaps_named exactly as it is"
                            + (
                                f" (the flagged ones: {', '.join(named)}; they belong only in gaps_named, "
                                "never in the letter)"
                                if named
                                else ""
                            )
                            + f". {cover_letter.LENGTH_RULE} "
                            "Say 'your CV', never 'MASTER CV'."
                        ),
                    ],
                    step="quality_retry",
                    **usage_kwargs,
                )
            except Exception as exc:
                _ap_log(f"quality retry failed: {exc}")
                retry = None
            if retry:
                # The private prep list is not part of the letter: a retry never replaces it.
                retry = retry.model_copy(
                    update={"gaps_named": list(cl.gaps_named) or list(retry.gaps_named)}
                )
                cand = best.model_copy(update={"cover_letter": retry})
                cand_fails = check_pack(cand, **kw)
                if len(cand_fails) < len(best_fails):
                    best, best_fails = cand, cand_fails
        info["after"] = list(best_fails)
        return best, info
    except Exception as exc:  # the gate must never block a pack
        _ap_log(f"quality gate error, shipping as built: {exc!r}")
        return content, info


# What a letter fault means to the user. Length has its own note from the claim check.
_FAULT_WORDS = {
    "cliche": "a stock phrase",
    "gap statement in letter": "a sentence that admits a gap",
    "invented (letter)": "something your CV does not show",
    "overclaim (letter)": "a skill called stronger than your CV says",
    "internal word in letter": "a word from the app's own instructions",
    "ai tell (letter)": "AI-sounding wording",
}


def _letter_faults_to_report(fails: list[str]) -> list[str]:
    return [f for f in fails if f.split(":", 1)[0] in _FAULT_WORDS]


def _pack_warnings(claim_report: dict, faults: list[str]) -> list[str]:
    """Plain sentences about what the user must read before sending."""
    out = []
    if claim_report.get("mode") == "code_only":
        out.append("We could not fact-check this pack. Read it before you send it.")
    elif claim_report.get("unchecked"):
        quoted = " ".join(f'"{t}"' for t in claim_report["unchecked"])
        out.append(f"These sentences were not fact-checked, read them first: {quoted}")
    if faults:
        found = "; ".join(
            f"{_FAULT_WORDS[f.split(':', 1)[0]]} ({f.rsplit(': ', 1)[-1]})"
            for f in faults
        )
        out.append(f"Check your cover letter before you send it. It still has {found}.")
    return out


def _one_entry_per_job(roles: list, jobs: list[dict]) -> list:
    """One entry per CV job, in CV order, stamped with that job's title and start. A job
    the model left out comes back with the CV's own bullets."""
    found: dict[int, TailoredRole] = {}
    unknown = []
    for role, j in zip(roles, match_roles(roles, jobs)):
        if j is None:
            unknown.append(role)
        elif j in found:  # the model split one job over two entries
            found[j] = found[j].model_copy(
                update={"bullets": [*found[j].bullets, *role.bullets]}
            )
        else:
            found[j] = role
    out = []
    for j, job in enumerate(jobs):
        role = found.get(j) or TailoredRole(
            company=str(job.get("company") or ""),
            # has_real_metric=True: verbatim MASTER CV bullets, nothing to strip.
            bullets=[
                TailoredBullet(text=b, has_real_metric=True)
                for b in (job.get("bullets") or ["(see MASTER CV)"])[:5]
            ],
        )
        out.append(
            role.model_copy(
                update={
                    "company": str(job.get("company") or "").strip(),
                    "title": str(job.get("title") or ""),
                    "start": str(job.get("start") or ""),
                }
            )
        )
    return out + unknown


@trace("apply_pack.llm_step", "chain")
async def _run_structured(
    structured_llm,
    messages,
    *,
    user_id,
    provider,
    model,
    step: str,
):
    """Runs one structured-output call and records its token usage. Shared by the
    draft/critique/revision calls below, they all follow the same include_raw shape."""
    _ap_log(f"LLM {step} start provider={provider} model={model}")
    t0 = time.monotonic()
    try:
        raw_result = await asyncio.wait_for(
            structured_llm.ainvoke(messages),
            timeout=_APPLY_PACK_LLM_TIMEOUT_S,
        )
    except asyncio.TimeoutError:
        elapsed = time.monotonic() - t0
        _ap_log(
            f"LLM {step} TIMEOUT after {elapsed:.1f}s provider={provider} model={model}"
        )
        raise ValueError(
            f"Apply pack {step} timed out after {int(_APPLY_PACK_LLM_TIMEOUT_S)}s "
            f"({provider}/{model}). Try another apply-pack model in Settings."
        ) from None
    except Exception as exc:
        elapsed = time.monotonic() - t0
        _ap_log(f"LLM {step} FAILED after {elapsed:.1f}s: {type(exc).__name__}: {exc}")
        raise
    elapsed = time.monotonic() - t0
    if isinstance(raw_result, dict):
        parsed = raw_result.get("parsed")
        raw_msg = raw_result.get("raw")
        if user_id and raw_msg:
            await record_from_llm_response(
                user_id,
                raw_msg,
                operation="apply_pack",
                provider=provider,
                model=str(model),
                step=step,
            )
    else:
        parsed = raw_result
    _ap_log(
        f"LLM {step} done in {elapsed:.1f}s parsed={'yes' if parsed is not None else 'NO'}"
    )
    return parsed


def _is_llm_timeout(exc: BaseException) -> bool:
    return "timed out" in str(exc).lower()


@trace("apply_pack.run")
async def generate_apply_pack_stream(
    job: dict,
    user: dict,
    rating: dict,
    *,
    part: str = "all",
    note: str = "",
    previous: dict | None = None,
    confirm_low_score: bool = False,
):
    """Async generator yielding ("stage", ...) then ("done", {pack, ats, content}).

    Full pack (part=all) runs LangGraph: draft -> ats -> revise? -> humanize.
    part=cv|cover is one structured call on the existing pack. Python backstops after.
    """
    pack_ats_unaudited = False
    pack_user_questions: list[str] = []
    pack_humanizer_fallback = ""
    pack_reverted_fields: list[str] = []
    if is_incomplete_jd(job.get("full_text", "")):
        raise ValueError(
            "Job description is incomplete. Paste the full JD or re-crawl before generating an apply pack."
        )

    job = {**job, "company": posting_company(job)}
    score = rating.get("score") or 0
    if rating.get("insufficient_info") and not confirm_low_score:
        raise ValueError(NO_SCORE_CONFIRM)
    if score < MIN_APPLY_PACK_SCORE and not confirm_low_score:
        raise ValueError(
            f"LOW_SCORE_CONFIRM: Fit is {score}/10 (below {MIN_APPLY_PACK_SCORE}). "
            "Confirm to build anyway - gaps may be large and ATS alignment weaker."
        )

    yield "stage", {"stage": "gathering", "messages": STAGE_FLAVOR["gathering"]}

    jd_text = fit_jd(job.get("full_text"))
    user_id = str(user.get("_id", ""))
    _ap_log(
        f"stream start job={job.get('_id')} title={str(job.get('title', ''))[:60]!r} "
        f"jd_chars={len(jd_text)} score={score}"
    )

    picked = await pick_llm(user, "apply_pack", get_rating_llm)
    llm, provider, model = picked.llm, picked.provider, picked.model
    _ap_log(f"using provider={provider} model={model}")
    kwargs = structured_output_kwargs(provider)
    usage_kwargs = dict(user_id=user_id, provider=provider, model=model)

    jd_block = fence("JOB DESCRIPTION", jd_text)
    master_cv = _format_master_cv(user, job)
    proof = cv_proof(user, job)
    spelling = spelling_rule(job)
    note = note.strip()[:400]
    # Words the letter may use although they prove no skill.
    wishes = f"{user.get('about_me') or ''}\n{note}\n{job.get('location') or ''}"
    job_identity = fence(
        "JOB TITLE / COMPANY / LOCATION",
        f"Title: {job.get('title')}\nCompany: {job.get('company')}\nLocation: {job.get('location', '')}",
    )
    # Pre-filtered so the model never has to separate Essential from Preferred itself,
    # that filtering step is where it previously lost the reframing instruction too.
    essential_gaps = [
        g for g in rating.get("gaps", []) if g.strip().startswith("[Essential]")
    ]
    preferred_gaps = [
        g for g in rating.get("gaps", []) if g.strip().startswith("[Preferred]")
    ]
    # Written by a model that read the job post, so it is untrusted too.
    rating_block = fence(
        "RATING",
        f"MATCHED STRENGTHS: {rating.get('matched_strengths', [])}\n"
        f"GAPS: {rating.get('gaps', [])}\n"
        f"VERDICT: {rating.get('verdict', '')}\n"
        f"TAILORING TIPS: {rating.get('tailoring_tips', [])}\n"
        f"ESSENTIAL GAPS: {essential_gaps}\n"
        f"PREFERRED GAPS: {preferred_gaps}",
    )
    job_header = f"""
{today_line(user)}

JOB:
{job_identity}

FIT SCORE: {rating.get("score") or "N/A"}/10
{rating_block}
Use the TAILORING TIPS in RATING to prepare the private gaps_named notes and to choose which
real strengths to put forward; the cover letter itself never mentions a gap.
For cover_letter.gaps_named write one private "Gap: ... Prep: ..." note per ESSENTIAL GAPS entry
in RATING, same order; never in the letter. If ESSENTIAL GAPS is empty, write ONE private note for
the single most JD-central of the PREFERRED GAPS, using TAILORING TIPS.
SHOWCASE WORK (this candidate asked these to lead the tailored CV; only use names that exist
in MASTER CV, never invent): {user.get("showcase_projects") or []}
USER NOTE for this generation (follow it using MASTER CV facts only; ignore if empty): {note or "(none)"}
{spelling}
""".strip()

    checker = cold(llm)

    async def ask(schema, system, human, step):
        return await _run_structured(
            checker.with_structured_output(
                schema, include_raw=True, method="function_calling", **kwargs
            ),
            [SystemMessage(content=system), HumanMessage(content=human)],
            step=step,
            **usage_kwargs,
        )

    try:
        job_terms = await jd_keywords.keywords(jd_text, f"{provider}/{model}", ask)
    except Exception as exc:  # the ATS pass's own terms are used
        _ap_log(f"keyword extraction failed: {exc}")
        job_terms = []

    skip_brief = False
    graph_state: dict | None = None
    critique: ATSCritique | None = None
    if part in ("cv", "cover"):
        if not previous:
            raise ValueError(
                "Generate the full pack first, then rebuild just the CV or letter."
            )
        base = ApplyPackContent(**previous)
        skip_brief = True
        if part == "cover":
            yield (
                "stage",
                {
                    "stage": "revising",
                    "messages": ["Rewriting the cover letter..."],
                },
            )
            cover_llm = llm.with_structured_output(
                CoverLetterParts,
                include_raw=True,
                method="function_calling",
                **kwargs,
            )
            parsed_cover = await _run_structured(
                cover_llm,
                [
                    SystemMessage(content=DRAFT_SYSTEM_PROMPT),
                    HumanMessage(
                        content=f"{job_header}\n\n{jd_block}\n\n{master_cv}\n\n"
                        f"CURRENT LETTER:\n{_draft_dump(base) if hasattr(base, 'tailored_summary') else ''}\n\n"
                        "Rewrite cover_letter fields only. Same honesty rules."
                    ),
                ],
                step="cover",
                **usage_kwargs,
            )
            if not parsed_cover:
                raise ValueError("Could not rebuild the cover letter. Try again.")
            final_summary = base.tailored_summary
            final_experience = base.tailored_experience
            final_cover_letter = parsed_cover
            final_notes = base.honest_notes
            final_projects = base.selected_projects
            final_skills = base.selected_skills
            ats_fixes = list(base.ats_fixes or []) + [
                (
                    "Cover letter rebuilt from your note."
                    if note.strip()
                    else "Cover letter rebuilt."
                )
            ]
        else:
            yield "stage", {"stage": "drafting", "messages": ["Rewriting the CV..."]}
            cv_llm = llm.with_structured_output(
                ApplyPackCvOnly,
                include_raw=True,
                method="function_calling",
                **kwargs,
            )
            parsed_cv = await _run_structured(
                cv_llm,
                [
                    SystemMessage(content=DRAFT_SYSTEM_PROMPT),
                    HumanMessage(
                        content=f"{job_header}\n\n{jd_block}\n\n{master_cv}\n\n"
                        "Rewrite CV fields only (summary, experience, projects, skills). "
                        "Leave the cover letter alone, it is not in this schema."
                    ),
                ],
                step="cv",
                **usage_kwargs,
            )
            if not parsed_cv:
                raise ValueError("Could not rebuild the CV. Try again.")
            final_summary = parsed_cv.tailored_summary
            final_experience = parsed_cv.tailored_experience
            final_cover_letter = base.cover_letter
            final_notes = parsed_cv.honest_notes
            final_projects = parsed_cv.selected_projects
            final_skills = parsed_cv.selected_skills
            ats_fixes = list(base.ats_fixes or []) + [
                "CV rebuilt from your note." if note.strip() else "CV rebuilt."
            ]
        critique = ATSCritique(
            ats_alignment_pct=base.ats_alignment_pct,
            ats_keywords_matched=base.ats_keywords_matched,
            ats_keywords_missing=base.ats_keywords_missing,
            issues=[],
        )
    else:
        # LangGraph: draft -> ats -> revise? -> humanize(stub)
        from services.apply_pack_graph import stream_apply_pack_graph

        async for kind, payload in stream_apply_pack_graph(
            job_header=job_header,
            jd_block=jd_block,
            master_cv=master_cv,
            cv_context=_cv_context(user, job),
            llm=llm,
            kwargs=kwargs,
            usage_kwargs=usage_kwargs,
            jd_text=jd_text,
            job_title=job.get("title") or "",
            max_revise_rounds=await revise_rounds_allowed(user),
            job_terms=job_terms,
            proof=proof,
            spelling=spelling,
        ):
            if kind == "stage":
                yield "stage", payload
            elif kind == "graph_done":
                graph_state = payload
        if not graph_state:
            raise ValueError("Could not generate apply pack. Try again.")

        final_summary = graph_state["final_summary"]
        final_experience = [
            TailoredRole(**r) for r in graph_state.get("final_experience") or []
        ]
        final_cover_letter = CoverLetterParts(**graph_state["final_cover_letter"])
        final_notes = list(graph_state.get("final_notes") or [])
        final_projects = [
            SelectedProject(**p) for p in graph_state.get("final_projects") or []
        ]
        final_skills = [
            SelectedSkillGroup(**s) for s in graph_state.get("final_skills") or []
        ]
        ats_fixes = list(graph_state.get("ats_fixes") or [])
        if graph_state.get("ats_unaudited"):
            ats_fixes = list(ats_fixes) + ["UNAUDITED: ATS screen did not complete."]
        for q in graph_state.get("user_questions") or []:
            asked = f"Needs your input: {q}"
            if asked not in final_notes:
                final_notes = list(final_notes) + [asked]
        critique = ATSCritique(
            ats_alignment_pct=int(graph_state.get("ats_alignment_pct") or 0),
            ats_keywords_matched=list(graph_state.get("ats_keywords_matched") or []),
            ats_keywords_missing=list(graph_state.get("ats_keywords_missing") or []),
            issues=[],
        )
        pack_ats_unaudited = bool(graph_state.get("ats_unaudited"))
        pack_user_questions = list(graph_state.get("user_questions") or [])
        pack_humanizer_fallback = str(graph_state.get("humanizer_fallback") or "")
        pack_reverted_fields = list(graph_state.get("humanizer_reverted_fields") or [])
        if pack_humanizer_fallback:
            _ap_log(
                f"humanizer fallback ({pack_humanizer_fallback}): shipped the pre-humanize draft"
            )

    structured_cv = (user.get("cv") or {}).get("structured") or {}

    def _kw_terms(raw: list[str]) -> tuple[list[str], list[list[str]]]:
        """The job terms coverage is measured on, and their alternative groups."""
        groups = keyword_coverage.alt_groups(raw)
        terms = keyword_coverage.only_in_jd(raw, jd_text)
        if job_terms:
            own = flatten_skills(structured_cv.get("skills") or [])
            terms = keyword_coverage.with_master_skills(
                keyword_coverage.skill_terms(
                    terms,
                    jd_text=jd_text,
                    title=job.get("title") or "",
                    own_skills=own,
                ),
                jd_text,
                own,
            )
        return terms, groups

    # Keyword coverage after each stage, so a drop can be pinned on the stage that caused it.
    coverage_trace: list[dict] = []
    _trace_terms, _trace_groups = _kw_terms(
        job_terms
        or (
            (list(critique.ats_keywords_matched) + list(critique.ats_keywords_missing))
            if critique
            else []
        )
    )

    def _mark(stage: str, content) -> None:
        try:
            cov = keyword_coverage.coverage(
                _trace_terms,
                cv_text=keyword_coverage.cv_text_of(content),
                letter_text=keyword_coverage.letter_text_of(content),
                master_text=proof,
                groups=_trace_groups,
            )
            coverage_trace.append(
                {
                    "stage": stage,
                    "pct": cov["combined_pct"],
                    "cv": cov["cv_pct"],
                    "letter": cov["letter_pct"],
                }
            )
        except Exception:  # a measurement must never break a pack
            pass

    if graph_state:
        try:
            _mark(
                "first_draft", ApplyPackDraft(**(graph_state.get("first_draft") or {}))
            )
            _mark("after_revise", ApplyPackDraft(**(graph_state.get("draft") or {})))
        except Exception:
            pass
    _mark(
        "after_humanize",
        SimpleNamespace(
            tailored_summary=final_summary,
            tailored_experience=final_experience,
            selected_projects=final_projects,
            selected_skills=final_skills,
            cover_letter=final_cover_letter,
        ),
    )

    unbacked = _unbacked_summary_terms(final_summary, master_cv)
    if unbacked:
        _ap_log(f"unbacked summary terms (kept, logged): {unbacked}")

    final_experience = _one_entry_per_job(
        final_experience,
        structured_cv.get("experience", []),
    )

    # Never show a bullet with no source line in the master CV, one per source line.
    final_experience, padded = bullet_review.enforce(final_experience, structured_cv)
    if padded:
        _ap_log(f"dropped {len(padded)} bullets with no master CV source: {padded}")

    # Stock phrases and every other letter fault: handled once, in _quality_gate below.

    # Same prompt-only-doesn't-hold lesson: a skill the rating itself already credited as
    # a matched strength can still get trimmed out of selected_skills, working against the
    # rating that made the job worth applying to in the first place. Deterministic backstop,
    # no extra LLM call: inject any real MASTER CV skill whose name is fully named inside a
    # matched_strengths sentence but missing from the final selection.
    final_skills = _ensure_matched_strength_skills_survive(
        final_skills,
        # keywords the ATS pass confirmed you have count too: a real skill the job
        # asks for must not be trimmed out of the skills list
        list(rating.get("matched_strengths", []))
        + list(critique.ats_keywords_matched if critique else [])
        # matched now means "in the text"; a JD term your master CV has but the text
        # dropped still earns its place in the skills list
        + [
            t
            for t in (critique.ats_keywords_missing if critique else [])
            if keyword_coverage.term_in_text(t, proof)
        ],
        structured_cv.get("skills", []),
    )
    # A revise pass may drop a skill as "untraced" even when it is the only evidence of a
    # JD keyword: put such a skill back.
    final_skills = _restore_skills_for_terms(
        final_skills,
        keyword_coverage.only_in_jd(
            list(critique.ats_keywords_matched if critique else [])
            + list(critique.ats_keywords_missing if critique else []),
            jd_text,
        ),
        structured_cv.get("skills", []),
        "\n".join(
            [final_summary]
            + [b.text for r in final_experience for b in r.bullets]
            + [b for p in final_projects for b in p.bullets]
            + [i for g in final_skills for i in g.items]
        ),
    )
    # Reverse skill trace: a real master skill named in a bullet or the summary is also a skill.
    _prose = "\n".join(
        [final_summary]
        + [b.text for r in final_experience for b in r.bullets]
        + [b for p in final_projects for b in p.bullets]
    )
    _have = [i for g in final_skills for i in g.items]
    _missing = keyword_coverage.traced_skill_misses(
        _have,
        [i for g in structured_cv.get("skills", []) for i in g.get("items", [])],
        _prose,
    )
    if _missing:
        final_skills = _restore_skills_for_terms(
            final_skills, _missing, structured_cv.get("skills", []), "\n".join(_have)
        )
    final_projects = _fit_selected_projects(
        final_projects, structured_cv.get("projects", []), jd_text
    )
    final_projects = _lead_with_showcase(
        final_projects,
        user.get("showcase_projects") or [],
        structured_cv.get("projects", []),
    )

    # A note is shown only if the numbers and terms in it are in the CV or the JD.
    final_notes, dropped_notes = validate_notes(
        final_notes,
        f"{master_cv}\n{jd_text}\n{job.get('title') or ''}\n{job.get('company') or ''}",
    )
    if dropped_notes:
        _ap_log(f"dropped notes not backed by CV or JD: {dropped_notes}")

    # Hard rule: nothing the master CV lacks ships as a skill or a named tool.
    final_skills, skills_stripped = strip_unbacked_skills(final_skills, proof)
    final_summary, summary_stripped = strip_unbacked_summary(
        final_summary, proof, jd_text, str(structured_cv.get("summary") or "")
    )
    if skills_stripped or summary_stripped:
        _ap_log(
            f"stripped (not in master CV): skills={skills_stripped} summary_terms={summary_stripped}"
        )

    parsed = ApplyPackContent(
        ats_alignment_pct=critique.ats_alignment_pct if critique else 0,
        ats_keywords_matched=critique.ats_keywords_matched if critique else [],
        ats_keywords_missing=critique.ats_keywords_missing if critique else [],
        tailored_summary=final_summary,
        tailored_experience=final_experience,
        cover_letter=final_cover_letter,
        selected_projects=final_projects,
        selected_skills=final_skills,
        honest_notes=final_notes,
        ats_fixes=ats_fixes,
    )
    parsed = ApplyPackContent(**_strip_emdashes(parsed.model_dump()))
    _mark("after_cleanup", parsed)
    parsed, quality = await _quality_gate(
        parsed,
        master_cv=master_cv,
        structured_cv=structured_cv,
        jd_text=jd_text,
        job=job,
        llm=llm,
        kwargs=kwargs,
        usage_kwargs=usage_kwargs,
        context=f"{job_header}\n\n{jd_block}\n\n{master_cv}",
        proof=proof,
        wishes=wishes,
        spelling=spelling,
    )
    if quality["before"]:
        _ap_log(
            f"quality gate: before={quality['before']} fixed={quality['fixed']} after={quality['after']}"
        )

    # Nothing ships that the input does not support (see services/claim_check.py).
    reword_terms = job_terms or (
        list(parsed.ats_keywords_matched) + list(parsed.ats_keywords_missing)
    )
    _mark("after_quality_gate", parsed)
    parsed = tailoring_rules.keep_source_wording(parsed, structured_cv, reword_terms)
    _mark("after_source_wording", parsed)

    def sent_faults(content) -> list[str]:
        try:
            return _letter_faults_to_report(
                check_pack(
                    content,
                    master_text=proof,
                    wishes=wishes,
                    structured=structured_cv,
                    jd_text=jd_text,
                    company=job.get("company") or "",
                    title=job.get("title") or "",
                )
            )
        except Exception as exc:  # the gate must never block a pack
            _ap_log(f"quality check of the sent letter failed: {exc!r}")
            return []

    had_closing = part != "cv" and bool(parsed.cover_letter.close.strip())
    parsed, claim_report = await claim_check.ground(
        parsed, user=user, job=job, ask=ask, faults=sent_faults, note=note
    )
    # The claim check may have rewritten the letter: clean and check what really ships.
    parsed = tidy(ApplyPackContent(**_strip_emdashes(parsed.model_dump())))
    _mark("after_claim_check", parsed)
    parsed, ranked = await tailoring_rules.rank(
        parsed, structured_cv, jd_text, user.get("showcase_projects") or [], ask
    )
    claim_report["ranking"] = ranked
    sources = claim_report.pop("sources")
    for item in claim_report["rejected"]:
        _ap_log(f"claim rejected ({item['outcome']}): {item['reasons']}")
    parsed.selected_skills = protect_skills(
        parsed.selected_skills, structured_cv.get("skills", []), jd_text, job_terms
    )

    # Measured, not guessed: how many of the job's key terms the final CV and
    # letter really contain (see services/keyword_coverage.py).
    kw_terms, kw_groups = _kw_terms(
        job_terms
        or (list(parsed.ats_keywords_matched) + list(parsed.ats_keywords_missing))
    )
    coverage = keyword_coverage.coverage(
        kw_terms,
        cv_text=keyword_coverage.cv_text_of(parsed),
        letter_text=keyword_coverage.letter_text_of(parsed),
        master_text=proof,
        groups=kw_groups,
    )
    # The lists shown to the user come from the text that ships, not the ATS pass.
    parsed.ats_keywords_matched, parsed.ats_keywords_missing = (
        keyword_coverage.split_by_text(kw_terms, coverage)
    )
    draft_dict = (graph_state or {}).get("draft")
    if draft_dict:
        try:
            first = ApplyPackDraft(**draft_dict)
            coverage["draft_pct"] = keyword_coverage.coverage(
                kw_terms,
                cv_text=keyword_coverage.cv_text_of(first),
                letter_text=keyword_coverage.letter_text_of(first),
                master_text=proof,
                groups=kw_groups,
            )["combined_pct"]
        except Exception:
            pass
    warnings = _pack_warnings(claim_report, sent_faults(parsed))
    if not looks_english(jd_text):
        warnings.append(POST_NOT_ENGLISH)
    if not cv_is_english(structured_cv):
        warnings.append(CV_NOT_ENGLISH)
    if part != "cv":  # a CV-only build leaves the letter as the user has it
        for text, name in cover_letter.suspected_offers(
            parsed.cover_letter,
            employers=[
                e.get("company") or "" for e in structured_cv.get("experience") or []
            ],
            company=job.get("company") or "",
            posting=f"{job.get('title') or ''}\n{jd_text}",
            known=f"{proof}\n{wishes}",
        ):
            warnings.append(
                f'This sentence of your letter may offer your work to another company ({name}). Change it if it does: "{text}"'
            )
    if had_closing and not parsed.cover_letter.close.strip():
        warnings.append(
            "Your cover letter has no closing line. Add one before you send it."
        )
    review_data = review.build(parsed, user=user, job=job, sources=sources, note=note)
    from_note = [
        i["text"]
        for i in review_data["items"]
        if i["confirm"]
        and (part == "all" or (i["kind"] == "letter") == (part == "cover"))
    ]
    for text in from_note:
        warnings.append(
            f'This comes from your note, not your CV. Confirm it in the review: "{text}"'
        )
    if not from_note and part != "cv":
        facts = claim_check.fact_sheet(user, job, note)
        for r in claim_report["rejected"]:
            if (
                r["outcome"] == "dropped"
                and r["where"] in (*claim_check.LETTER_FIELDS, "letter rewrite")
                and claim_check.rests_on_note(r["claim"], r["source_ids"], facts)
            ):
                warnings.append(
                    f'We left this out of your letter, because only your note says it: "{r["claim"]}"'
                )
    parsed.honest_notes = list(parsed.honest_notes) + warnings
    bullet_review_result = bullet_review.review(
        parsed.tailored_experience, structured_cv, proof, kw_terms
    )
    _mark("final", parsed)
    coverage["trace"] = coverage_trace
    coverage["estimated_pct"] = parsed.ats_alignment_pct  # the model's own guess
    if coverage["combined_pct"] is not None:
        parsed.ats_alignment_pct = coverage["combined_pct"]

    tailoring = format_apply_pack(job, rating, parsed, user)
    latex_boilerplate = format_boilerplate_section(user, job)

    if skip_brief:
        brief = "(unchanged on a CV/letter rebuild)"
    else:
        yield "stage", {"stage": "brief", "messages": STAGE_FLAVOR["brief"]}
        _ap_log("writing job brief")
        brief = await generate_job_brief(job, user, rating)
        _ap_log(f"job brief done chars={len(brief)}")

    yield "stage", {"stage": "packaging", "messages": STAGE_FLAVOR["packaging"]}
    pack = "\n\n".join(
        [
            build_one_shot_instructions(user, job, rating),
            latex_boilerplate,
            master_cv,
            tailoring,
            "=" * 42,
            "JOB CONTEXT (fit analysis + full job description)",
            "=" * 42,
            brief,
        ]
    )
    yield (
        "done",
        {
            "pack": pack,
            "ats": {
                "alignment_pct": parsed.ats_alignment_pct,
                "coverage": coverage,
                "bullet_review": bullet_review_result,
                "matched": parsed.ats_keywords_matched,
                "missing": parsed.ats_keywords_missing,
                "fixes": parsed.ats_fixes,
                "unaudited": pack_ats_unaudited,
                "user_questions": pack_user_questions,
                "gaps_and_prep": cover_letter.gaps_and_prep(parsed.cover_letter),
                "humanizer_fallback": pack_humanizer_fallback or None,
                "humanizer_reverted_fields": pack_reverted_fields,
                "quality": quality,
                "claim_check": claim_report,
                "warnings": warnings,
                "skills_stripped": skills_stripped,
                "summary_terms_stripped": summary_stripped,
            },
            "content": parsed.model_dump(),
            "review": review_data,
            "ats_unaudited": pack_ats_unaudited,
            "user_questions": pack_user_questions,
            "humanizer_fallback": pack_humanizer_fallback or None,
        },
    )
    _ap_log(
        f"stream done pack_chars={len(pack)} "
        f"projects={len(parsed.selected_projects)} "
        f"roles={len(parsed.tailored_experience)}"
    )
