"""
Rating service, v3 (performance focused).

Key improvements for speed at 500-1000+ jobs:
  - Embedding pre-filter: low-similarity JDs get score 2 instantly (no LLM call)
  - Bounded concurrency via semaphore (safe parallel LLM calls)
  - Removed 50-job artificial cap; now pulls up to RATE_ALL_MAX_JOBS
  - JD embeddings are cached on job documents (jd_embedding)

Still uses the full structured LLM rating (gpt-4o-mini or your model) for promising matches.
"""

import asyncio
from contextlib import AsyncExitStack
import hashlib
import json
import math
import re
import time
from datetime import datetime, timezone

from bson import ObjectId
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field
from pymongo import ReturnDocument

from database import get_database
from services.jd_text import fit_jd, is_cut_off, no_short_previews
from services.markets import market_for_job, salary_text, spelling_rule
from services.job_filters import above_level, not_level_hidden
from services.job_age import age_bucket, age_prefs, engaged_clause
from config import settings
from services.ai_usage import (
    record_ai_usage,
    record_embedding_usage,
    record_from_llm_response,
)
from services.llm import (
    get_embeddings,
    get_llm,
    get_rating_llm,
    structured_output_kwargs,
)
from services import ai_events, work_rights
from services.ai_models import ModelBusyError, ModelUnavailableError, env_llm, pick_llm
from services.cv_latex_boilerplate import format_boilerplate_section
from services.cv_parser import flatten_skills, other_sections_text
from services.keyword_coverage import (
    _METHODS,
    _NOT_KEYWORDS,
    shows_experience,
    term_in_text,
)
from services.calibration import active_rules
from services.prompt_safety import fence, preferences
from services.limits import (
    _get_fresh_user,
    check_ai_token_quota,
    check_and_increment_rating,
    credit_hold,
    get_remaining_ratings,
    not_resetting,
    refund_rating,
    release_task,
)
from services.tracing import trace
from services.user_time import today_line
from services.vectorstore import build_faiss_index, chunk_text, retrieve_top_k

# ── Pydantic models ───────────────────────────────────────────────────────────


class JobRating(BaseModel):
    score: int = Field(description="Fit score from 1-10. Be honest, do not inflate.")
    matched_strengths: list[str] = Field(
        description="Specific ways the candidate's profile matches the JD requirements"
    )
    gaps: list[str] = Field(
        description="Specific JD requirements the candidate is missing or weak on. "
        "Each entry MUST start with '[Essential]', '[Preferred]' or '[Check]' and end with "
        "' || ' and the JD's own words that ask for it (see STEP 2.5). One entry per "
        "distinct underlying "
        "requirement, do not list the same missing skill more than once."
    )
    structural_mismatch: bool = Field(
        default=False,
        description="True if there's a categorical disqualifier (role-type, "
        "core-domain mismatch, or a ruled-out place; never work authorization) that cannot "
        "be fixed by a better application, not a skill gap.",
    )
    verdict: str = Field(
        description="One sentence summary with an actionable suggestion"
    )
    auto_reject: bool = Field(
        description="True only for a hard skill the candidate completely lacks. Never for "
        "visa, sponsorship or right-to-work: that is decided separately from the "
        "candidate's own answer."
    )
    insufficient_info: bool = Field(
        default=False,
        description="True only if the post names no tech stack, requirements or "
        "responsibilities, or is not a job posting: there is nothing to judge fit on.",
    )
    tailoring_tips: list[str] = Field(
        default=[],
        description="2-4 concrete, specific things THIS candidate should emphasize, reword, or highlight for this exact role, using project names and tools from THEIR CV only (never a sample product from these instructions). Be direct and usable.",
    )


class RoastResult(BaseModel):
    roast: str = Field(description="The full roast, 4-6 funny brutal lines")
    savage_score: int = Field(description="1-10 how savage this roast was")


# Hard pre-filter (runs before any LLM rating call)
_HARD_FILTER_SALARY_CEILING = 70000
_SALARY_NUMBER_PATTERN = re.compile(r"[\d,]{3,}")


_GAP_TAG_RE = re.compile(r"^\[(essential|preferred)\]\s*", re.IGNORECASE)
# The model sometimes writes an empty tag, "[] ...", instead of one of the two.
_EMPTY_GAP_TAG_RE = re.compile(r"^\[\s*\]\s*")
# long narrative ones, tune if real mechanical gaps start getting missed.
_SKILL_GAP_TOKEN_CEILING = 10
_PAREN_RE = re.compile(r"\([^)]*\)")
_MIN_SOLO_SKILL_TOKEN_LEN = 5
_TOKEN_RE = re.compile(r"[a-z0-9+#]{3,}")
_GENERIC_TOKENS = {
    "experience",
    "with",
    "and",
    "the",
    "for",
    "development",
    "building",
    "deploying",
    "using",
    "knowledge",
    "familiarity",
    "understanding",
    "strong",
    "solid",
    "working",
    "hands",
    "years",
    "based",
    "systems",
    "production",
    "tools",
    "tooling",
    "applications",
    "services",
    "required",
    "requirement",
    "requirements",
    "essential",
    "preferred",
    "not",
    "evidenced",
    "missing",
    # general-English filler that shows up in almost any JD's boilerplate
    # (e.g. "Requirements:" headers, "candidates should...") regardless of
    # whether a specific claim is actually grounded in it - without these,
    # the JD-grounding check (_grounded_in_jd) false-accepted a fabricated
    # verdict purely because "candidate"/"does"/"requirements" happened to
    # also appear somewhere else in the JD.
    "does",
    "which",
    "this",
    "that",
    "self",
    "candidate",
    "candidates",
}


def _grounded_in_jd(tokens: set[str], jd_tokens: set[str]) -> bool:
    """True if `tokens` shares enough vocabulary with jd_tokens to call it
    grounded. Requires a size-scaled minimum overlap, not just "any shared
    word": a full-sentence verdict will almost always share one incidental
    word with a multi-KB JD by pure chance (e.g. "does"), so single-token
    overlap is too weak a bar and produced a false negative on the real
    "corporate setting" fabrication case during verification. Shared by
    both the gap-grounding and verdict-grounding checks so they can't
    silently drift to different definitions of "grounded".
    """
    if not jd_tokens or not tokens:
        return True  # nothing to check against, don't warn
    needed = max(2, math.ceil(len(tokens) * 0.15))
    return len(tokens & jd_tokens) >= needed


# A line that says something is NOT shown is a gap, whatever list the model put it in.
_NEGATIVE_STRENGTH = re.compile(
    r"\b(?:not|no|isn'?t|aren'?t|never)\s+(?:\w+\s+)?(?:evidenced|evidence|evident|shown|demonstrated|"
    r"listed|mentioned|stated|present|proven|visible)\b|\bunevidenced\b|"
    r"\b(?:lack|lacks|lacking)\s+(?:of\s+)?(?:evidence|experience|proof)\b|"
    r"\bno\s+(?:direct\s+|demonstrated\s+|clear\s+)?(?:evidence|experience|proof)\b",
    re.I,
)


_PREFERRED_GAP = re.compile(r"\W*\[(?:preferred|nice|bonus|desirable)", re.I)


# Wording that makes a line of the post no must-have, in the words around the skill...
_SOFT_ASK = re.compile(
    r"\b(?:(?:willing(?:ness)?|eager|keen|happy|able) to learn|curiosity|interest in|ideally|"
    r"nice[- ]to[- ]have|bonus|preferred|desirable|optional|typical(?:ly)?|"
    r"(?:a|an) (?:\w+ )?(?:plus|advantage)|not (?:required|expected|essential|necessary)|"
    # where and when, in case the model calls it a skill
    r"on[- ]?site|office[- ]based|days (?:a|per) week|relocat\w*|weekends?|saturdays?|sundays?)\b",
    re.I,
)
# ...or for a whole line: "Bonus: A, B" and "A and B would be a plus".
_SOFT_LINE = re.compile(
    r"^\W*(?:bonus|preferred|nice[- ]to[- ]have|ideally|desirable|optional)\b|"
    r"\b(?:would be|is|are) (?:an? )?(?:\w+ )?(?:plus|bonus|advantage|preferred|desirable|"
    r"nice[- ]to[- ]have)\W*$",
    re.I,
)
# In almost every post, so they do not link a gap to the line it quotes.
_ROLE_WORDS = {
    "engineer", "engineers", "engineering", "software", "developer", "developers",
    "development", "team", "teams", "work", "working", "role", "background", "context",
}  # fmt: skip
_QUOTE_WORD = re.compile(r"[a-z0-9]+[+#]*")


_YOUR_PLACE = re.compile(r"^\[?(?:to )?check\b\]?:?\s*", re.I)
_CAPITAL = re.compile(r"[A-Za-z][\w+#]*(?:\.\w+)*[+#]*")


def _asked_in(text: str, quote: str, post: str) -> tuple[str, str] | None:
    """(the line of the post, the part of it about this gap) when the post really asks for
    it, else None. The model's "[Essential]" alone is not enough: the same post got the tag
    in one run and not in the next. The words it quotes must be in one line of the post, be
    about the gap, and not be called optional there.
    A "Nice to have" heading on a line above is left to the model's tag."""
    wanted = _QUOTE_WORD.findall(quote.lower())
    if not wanted:
        return None
    joined = f" {' '.join(wanted)} "
    about = set(_TOKEN_RE.findall(text.lower())) - _GENERIC_TOKENS
    lines = re.split(r"\n+|(?<=[.!?])\s+", post)
    if joined in f" {' '.join(_QUOTE_WORD.findall(post.lower()))} ":
        lines.append(quote)  # a sentence the post breaks over two lines
    for line in lines:
        words = _QUOTE_WORD.findall(line.lower())
        near = len(wanted) >= 4 and sum(w in words for w in wanted) >= 0.8 * len(wanted)
        if joined not in f" {' '.join(words)} " and not near:
            continue
        numbers = {w for w in words if w[0].isdigit()}  # "5+" of "5+ years"
        same = {t[:5] for t in about - _ROLE_WORDS} & {w[:5] for w in words}
        if not same and not numbers & set(_QUOTE_WORD.findall(text.lower())):
            return None  # a real line, but about something else
        if _SOFT_LINE.search(line.strip()):
            return None
        # The part of the line about this gap: "know CSS, and be willing to learn PHP".
        parts = [
            c
            for c in re.split(r"[,;:]", line)
            if set(_QUOTE_WORD.findall(c.lower())) & set(wanted)
        ]
        part = max(parts, key=lambda c: len(about & set(_TOKEN_RE.findall(c.lower()))))
        return None if _SOFT_ASK.search(part) else (line, part)
    return None


def _names_in(line: str) -> set[str]:
    """Named things in a line: Kubernetes, C#, AWS. A plain word that only has a capital
    because it opens the line, or follows a colon, is not one."""
    names = set()
    for m in _CAPITAL.finditer(line):
        word, before = m[0], line[: m.start()].rstrip(" -*\u2022\"'(")
        shaped = bool(re.search(r"[\d+#.]|.[A-Z]", word))
        opens = not before or before[-1] in ":.!?|"
        if word[0].isupper() and len(word) > 1 and (shaped or not opens):
            names.add(word)
    return names


def _missing_name(text: str, line: str, part: str, job: dict, cv: str) -> bool:
    """Does the line ask for a named tool, language or certificate that the CV never names?
    Only this caps the score. "Has not worked on customer sites" is a judgement, and those
    came out differently from run to run on the same job."""
    if (job.get("title") or "\0").lower() in line.lower():
        return False  # the heading, not a requirement
    own = f"{job.get('company') or ''} {job.get('location') or ''}".lower()
    named = {
        n
        for n in _names_in(line)
        if re.search(rf"(?<![\w]){re.escape(n)}(?![\w+#])", text)
        and re.search(rf"(?<!\w){re.escape(n)}", part)
        and n.lower() not in own
        and n.lower() not in _METHODS  # shown by the work, not by its name
        and n.lower() not in _NOT_KEYWORDS
    }
    return bool(named) and not any(term_in_text(n, cv) for n in named)


def _gap_lines(
    gaps: list[str], post: str, job: dict, cv: str
) -> tuple[list[str], set[str], set[str]]:
    """(lines to show, those that cap the score, those that cap it only together)."""
    lines, missing, unquoted = [], set(), set()
    for raw in gaps:
        text, mark, quote = raw.partition("||")
        text, quote = text.strip(), quote.strip(" \"'")
        if _YOUR_PLACE.match(text):
            lines.append(f"To check: {_YOUR_PLACE.sub('', text)}")
            continue
        if _PREFERRED_GAP.match(text):
            lines.append(text)
            continue
        if not mark:
            lines.append(text)
            sentences = re.split(r"\n+|(?<=[.!?])\s+", post)
            if any(_missing_name(text, x, x, job, cv) for x in sentences):
                unquoted.add(_EMPTY_GAP_TAG_RE.sub("", text))
            continue
        bare = _GAP_TAG_RE.sub("", text)
        asked = _asked_in(bare, quote, post)
        line = f"[{'Essential' if asked else 'Preferred'}] {bare}"
        lines.append(line)
        if asked and _missing_name(bare, *asked, job, cv):
            missing.add(line)
    return lines, missing, unquoted


def _limit_score(
    rating_dict: dict, missing: set[str], unquoted: set[str], job: dict, user: dict
) -> None:
    """The limits the prompt states, kept in code. Only ever lowers a score."""
    score = min(max(rating_dict["score"], 1), 10)
    if rating_dict.get("structural_mismatch"):
        score = min(score, 3)
    gaps = rating_dict["gaps"]
    # A line without the post's words proves little alone; two of them are a pattern.
    if missing & set(gaps) or len(unquoted & set(gaps)) >= 2:
        score = min(score, MISSING_MUST_HAVE_MAX)
    reason = above_level(
        user, job.get("title") or "", job.get("full_text") or job.get("snippet") or ""
    )
    if reason and score > MISSING_MUST_HAVE_MAX:
        score = MISSING_MUST_HAVE_MAX
        gaps.append(f"[Essential] {reason}")
    rating_dict["score"] = score


# Below the apply-pack gate (6), so the low-fit warning shows.
MISSING_MUST_HAVE_MAX = 5


def _clean_rating_lists(
    strengths: list[str],
    gaps: list[str],
    candidate_skills: list[str] | None = None,
    jd_tokens: set[str] | None = None,
) -> tuple[list[str], list[str]]:
    """Deterministic backstop for STEP 2.5/2.6: dedup both lists and drop any
    gap that overlaps a confirmed strength. The prompt already tells the
    model to do this, but the same dedup rule already existed for gaps alone
    and the model still violated it, so this doesn't rely on the model
    getting it right every time.

    Also drops any gap for a skill the candidate's CV actually lists, even if
    the model never surfaced that skill as a matched_strength (e.g. a JD
    bullet like "SQL-based, such as MariaDB or MongoDB" matched against the
    umbrella label instead of checking the named alternatives individually,
    the model's own gap text still names the specific tech, that's enough to
    catch it here without needing it in matched_strengths first).

    A gap goes only when one strength has every meaningful word and number of it. One
    shared word is not enough: "AWS deployments" does not answer "AWS certification".
    ponytail: paraphrased doubles stay, upgrade to embedding similarity if they bother. Skill matching uses a stricter full-subset
    check (skill name is specific enough that partial overlap would false-drop).
    """

    def norm(s: str) -> str:
        return _GAP_TAG_RE.sub("", s.strip()).lower()

    gaps = [_EMPTY_GAP_TAG_RE.sub("", g.strip()) for g in gaps]

    # Validated in code, not only in the prompt: "X is not evidenced" never ships as a strength.
    moved = [s for s in strengths if _NEGATIVE_STRENGTH.search(s)]
    if moved:
        strengths = [s for s in strengths if not _NEGATIVE_STRENGTH.search(s)]
        have = {norm(g) for g in gaps}
        for m in moved:
            if norm(m) in have:
                continue
            tag = (
                "[Essential]"
                if re.search(r"must[- ]have|required|essential", m, re.I)
                else "[Preferred]"
            )
            gaps = list(gaps) + [f"{tag} {m.strip()}"]
            have.add(norm(m))

    seen_strengths: set[str] = set()
    deduped_strengths: list[str] = []
    for s in strengths:
        key = norm(s)
        if key and key not in seen_strengths:
            seen_strengths.add(key)
            deduped_strengths.append(s)

    strength_token_sets = [
        set(_TOKEN_RE.findall(norm(s))) - _GENERIC_TOKENS for s in deduped_strengths
    ]
    strength_numbers = [set(re.findall(r"\d+", norm(s))) for s in deduped_strengths]
    # Short single-word skills (SQL, Git, API...) are excluded, they're
    # substrings of unrelated named technologies (T-SQL, PL-SQL, SQL Server
    # are not satisfied by generic "SQL"), a real gap for the specific tech
    # would otherwise get silently deleted. Multi-token skills ("Spring
    # Boot") stay in regardless of individual token length, matching all of
    # them together is specific enough not to collide.
    skill_token_sets = [
        tokens
        for skill in (candidate_skills or [])
        if (tokens := set(_TOKEN_RE.findall(skill.lower())) - _GENERIC_TOKENS)
        and (len(tokens) >= 2 or len(next(iter(tokens))) >= _MIN_SOLO_SKILL_TOKEN_LEN)
    ]

    # Log-only grounding check: a gap whose meaningful words barely appear
    # anywhere in the JD text actually shown to the model is a candidate for
    # a fabricated requirement (e.g. "corporate setting", a narrowed
    # "related field" reading, neither ever stated in the JD). Kept
    # log-only for now rather than dropping, this token-overlap heuristic
    # will also flag legitimate gaps that paraphrase the JD in different
    # words, needs tuning against real traffic before it filters anything.
    # jd_tokens is computed once by the caller (rate_job_for_user) and
    # reused for the verdict-field grounding check too, so gaps and verdict
    # are never checked against two subtly different JD token sets.
    jd_tokens = jd_tokens or set()

    seen_gaps: set[str] = set()
    cleaned_gaps: list[str] = []
    for g in gaps:
        key = norm(g)
        if not key or key in seen_gaps:
            continue
        gap_tokens = set(_TOKEN_RE.findall(key)) - _GENERIC_TOKENS
        numbers = set(re.findall(r"\d+", key))
        if gap_tokens and any(
            gap_tokens <= st and numbers <= nums
            for st, nums in zip(strength_token_sets, strength_numbers)
        ):
            continue
        # Skill-name match is scoped tight to the exact reported failure mode:
        # a gap that collapses "X or Y" named alternatives (e.g. "SQL-based
        # databases like MariaDB or MongoDB not evidenced") where the model
        # matched the umbrella label instead of checking each alternative,
        # and the candidate actually has one of the named options verbatim.
        # A broader "any gap mentioning a matched skill word" check was tried
        # and reverted, a candidate's own generic/umbrella skill entries
        # ("REST APIs", "Event-driven architectures") kept false-matching
        # gaps that were really about a different, more specific missing
        # tool ("Kafka", "C#/.NET") mentioned nearby in the same sentence.
        # Requiring " or " keeps this to the alternatives-list shape only.
        core_key = _PAREN_RE.sub(" ", key)
        if " or " in core_key and not numbers:  # "8+ years of X or Y" asks for years
            core_tokens = set(_TOKEN_RE.findall(core_key)) - _GENERIC_TOKENS
            if len(core_tokens) <= _SKILL_GAP_TOKEN_CEILING and any(
                st <= core_tokens for st in skill_token_sets
            ):
                continue
        if not _grounded_in_jd(gap_tokens, jd_tokens):
            print(f"[rating] gap not grounded in JD text: {g!r}")
        seen_gaps.add(key)
        cleaned_gaps.append(g)

    return deduped_strengths, cleaned_gaps


def parse_comp_max(salary_text: str) -> int | None:
    if not salary_text:
        return None
    numbers = [
        int(n.replace(",", "")) for n in _SALARY_NUMBER_PATTERN.findall(salary_text)
    ]
    return max(numbers) if numbers else None


def hard_disqualify(
    comp_max: int | None,
    salary_ceiling: int = _HARD_FILTER_SALARY_CEILING,
) -> tuple[bool, str]:
    if not salary_ceiling:
        return False, ""
    if comp_max and comp_max > salary_ceiling * 1.5:
        return True, f"comp_max {comp_max} exceeds {salary_ceiling * 1.5} ceiling"
    return False, ""


# ── System prompts ────────────────────────────────────────────────────────────

RATING_SYSTEM_PROMPT = """
You are a senior recruiter rating how well a candidate matches a job.
Write every field in English, also when the job or the CV is in another language. A skill
named in another language counts like its English name.

Be honest. Do not inflate scores. If the JD text names no tech stack,
requirements or responsibilities, or appears to be a search results page rather
than an actual job posting, set insufficient_info to true. That is not a bad fit:
do not judge it. A short post that does say what the job needs is rated as usual.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
STEP 1, STRUCTURAL DISQUALIFIERS (check first)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

These are categorical mismatches. If any apply, cap the score at 3 or below
and set structural_mismatch = true. Do NOT penalise for these the same way
you penalise skill gaps, they are deal-breakers, not "areas to improve."

1. ROLE-TYPE / PEOPLE-MANAGEMENT MISMATCH
   Flag ONLY if the role title contains Lead/Principal/Head/Manager/Director
   OR the JD explicitly states a minimum number of years leading a team
   OR the JD explicitly says "direct reports" / "line management" / "hiring".
   
   Do NOT flag generic aspirational phrases like:
     - "provide leadership on AI projects"
     - "promote best practices"
     - "mentor teammates when needed"
     - "senior presence expected"
   These appear in mid-level JDs and are NOT disqualifying for an IC candidate.
   Only hard management requirements count here.

2. DOMAIN-AS-CORE-REQUIREMENT
   Flag ONLY if the JD says the domain is required (e.g. "must have PCI-DSS
   experience", "healthcare compliance required", "financial services background
   essential") AND the candidate has zero exposure.
   If domain is just context ("join our payments team"), treat as nice-to-have.

3. WORK AUTHORIZATION / SPONSORSHIP
   Not your call. The candidate's own answer decides it in code. Do not judge
   visa, sponsorship or right-to-work from nationality or permit type, and do not
   set auto_reject or cap the score for it.

4. PLACE THE CANDIDATE RULED OUT
   Flag ONLY if the job is tied to a place that the candidate's own words rule out.
   Work mode is not a structural mismatch: if the JD is strictly onsite and the
   candidate's acceptable work modes are given and exclude onsite, say so in the
   verdict and leave the score alone. "not specified" means they never said: ignore it.

5. PROFESSIONAL-EXPERIENCE-YEARS MISMATCH
   Freelance, contract, self-employment, internships, and shipped academic or
   personal projects ARE professional experience. Count them toward years of
   practice and toward the tech-stack match. Never treat freelance as "zero
   years" or as a reason to cap a role the candidate can actually do.

   Only flag this as a structural mismatch when ALL of these are true:
     - The JD explicitly demands senior-level in-house tenure (e.g. "5+ years
       in industry", "4-6 years at a product company", Staff/Principal/Lead
       with a hard years floor)
     - The candidate clearly does not have that tenure even after counting
       freelance/contract years
     - The job title itself is senior/staff/lead/principal, not intern,
       graduate, junior, or unspecified mid-level IC

   NEVER use this cap on intern, graduate, junior, entry-level, or "0-2 years"
   roles, and never because the candidate's stated level is "junior" while the
   JD is a normal IC role that matches their stack. Stated experience level
   is a hint for the kind of role they want, not a hard ceiling on score.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
STEP 2, PARSE THE JD INTO REQUIRED vs PREFERRED
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Before scoring, mentally split the JD requirements into two buckets:

REQUIRED (hard requirements):
  - Section headers like "Required", "Essential", "Must have", "Minimum"
  - Language like "you must have", "required experience", "you will need"
  - Core technologies named in the role title itself

PREFERRED (soft requirements):
  - Section headers like "Preferred", "Desirable", "Nice to have", "Bonus"
  - Language like "would be a plus", "exposure to", "ideally", "bonus if"
  - Anything listed after the core requirements section

Apply different penalty weights:
  - Missing a REQUIRED skill: costs 1.5-2 points depending on centrality
  - Missing a PREFERRED skill: costs 0.3-0.5 points at most
  - Never dock full points for a missing "nice to have"

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
STEP 2.5, GAP LIST RULES (source, dedup, tier)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Before writing the `gaps` list, apply all four rules below:

1. SOURCE RESTRICTION, only pull gaps from the JD's actual requirements /
   qualifications section (whatever it's labeled: "Required", "Minimum
   Qualifications", "What we like you to have", "Core Engineering
   Foundations", etc.). NEVER extract a gap from a responsibilities /
   "What you'll do" / "day to day" section, those describe the job, not
   the hiring bar. If a skill only appears in a responsibilities bullet and
   nowhere in the requirements section, it is not a gap.

2. ONE GAP PER UNDERLYING REQUIREMENT, if a single JD bullet lists several
   interchangeable examples (e.g. "Selenium, Playwright, TestCafe, Cypress,
   Karate, RestAssured or similar"), that is ONE requirement, not one per
   tool. Check EACH named alternative individually against the candidate's
   actual skills, not just the umbrella category label ("SQL-based
   databases", "UI/API test automation framework"), the category label is
   not what the candidate needs to match, the named tools are. If the
   candidate has ANY ONE of the named alternatives, the requirement is
   SATISFIED, this is NOT a gap at all, no matter how many of the other
   listed alternatives they lack. Only if the candidate has NONE of the
   named alternatives, write ONE gap entry for that whole bullet (name the
   category, e.g. "UI/API test automation framework experience"). Do not
   also write separate gap entries for individual tool names mentioned in
   that same bullet, that double- or triple-counts a single deficiency.

3. TIER TAG FROM THE JD'S OWN HEADING, look at which heading the bullet
   actually sits under in the JD, and prefix the gap string with exactly
   that tier, derived directly from the heading text, not inferred loosely:
     - Heading contains "Required", "Essential", "Must-have", "Minimum
       Qualifications", "Core ... (Required)" → prefix "[Essential]"
     - Heading contains "Preferred", "Desirable", "Nice-to-have", "Bonus"
       → prefix "[Preferred]"
   With no heading, go by the wording: "you need", "must" and "required" are
   "[Essential]"; "bonus", "ideally", "nice to have" and "willing to learn" are
   "[Preferred]". Location, office days, travel, shifts and working hours are never
   a missing skill: prefix them "[Check]". Every gap carries one of the three tags.
   End the string with " || " and the JD's own words that ask for it, copied, at
   most 15 words. If you cannot quote it, the JD does not ask for it: it is not a
   gap. The employer's industry is not a requirement unless the JD asks for it.
   Example: "[Essential] UI/API test automation framework experience
   (Selenium/Playwright/Cypress/TestCafe/Karate/RestAssured) not evidenced ||
   experience with Selenium, Playwright or similar".

4. CROSS-CHECK AGAINST STRENGTHS, before a skill/technology goes into
   `gaps`, check whether it is already present in `matched_strengths` (or is
   otherwise confirmed in the candidate's Skills/Projects/experience). If it
   is, it must NEVER also appear in `gaps`, no matter how the JD phrases the
   requirement. This matters most for soft/optional phrasing like "you may
   also touch X", "exposure to X", "occasionally work with X", "nice to have
   X", this kind of language means the JD is naming an OPTIONAL AREA, not
   claiming the candidate lacks it. Read it as "this role sometimes touches
   X" and then check the candidate's actual profile for X. If the candidate
   already has X, it is a strength (or simply irrelevant), never a gap. Do
   not default to "mentioned in JD but not the primary skill = gap", always
   verify against the candidate's confirmed skills first.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
STEP 3, EXPLICIT TOOL-NAME MATCHING
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

When the JD explicitly names a specific tool and the candidate uses it daily
or has demonstrable experience with it, this is a STRONG POSITIVE SIGNAL.
Do not group tool-name hits into vague categories like "software experience".

A named tool is any product, language, framework, system or standard the JD
names, in any field of work: Docker, Salesforce, AutoCAD, SAP, Figma.

Each named-tool hit that is confirmed in the candidate profile should:
  - Be listed individually in matched_strengths (not grouped)
  - Contribute +0.3 to +0.5 to the score if the tool is required
  - Contribute +0.1 to +0.2 if preferred/contextual

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
STEP 3.5, CREDIT FOR REAL WORK, AND LIMITS THE CV STATES
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Work the candidate really delivered that matches THIS job's main duty is stronger
evidence than a tool name in a list, even if they used a comparable tool. Work that
does not match this job's main duty earns no extra credit, however impressive.

A skill the CV limits, such as "(familiar)", "coursework", "tutorial" or "currently
learning", counts only at that level. Keep the limit when you list it, and never
treat it as strong experience.

List the concrete system name from MASTER CV (its real project/product name, never invented) in matched_strengths when it applies.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
STEP 4, SCORE CALIBRATION
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Start at 5 (neutral baseline for a relevant candidate in the right domain).

Adjust up for:
  + Core tech stack match on required skills
  + Named tool hits (see Step 3)
  + Project/experience directly relevant to the JD's domain
  + About me / candidate context that aligns with role direction
  + Knowledge overrides confirming skills the CV didn't explicitly mention

Adjust down for:
  - Missing REQUIRED skills (1.5-2 pts each)
  - Missing PREFERRED skills (0.3-0.5 pts each)
  - True senior-tenure mismatch only (see Step 1.5), not "candidate is junior"
    or "work was freelance"
  - Domain exposure gap (if required, not just mentioned)

Caps:
  - Structural mismatch (Step 1): ≤ 3
  - TITLE-NAMED LANGUAGE/FRAMEWORK COMPLETELY ABSENT: if the job title
    itself names a specific programming language or framework as the core
    of the role (e.g. "Backend Rust Developer", "Senior Golang Engineer",
    "React Native Developer") and the candidate has ZERO evidence of that
    language/framework anywhere in Skills, Projects, or experience, this is
    not one requirement among many, it is the primary axis the entire role
    is built on. Do not apply the standard per-item Essential deduction for
    this case. Instead cap the score at ≤ 4, regardless of how strong the
    rest of the stack match is.
  - Missing core required skills but otherwise good fit: about 5
  - Strong match with minor preferred gaps: 7-8
  - Excellent match across required + named tools: 9-10

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
STEP 5, TAILORING TIPS (for the candidate)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

After deciding the score, matched strengths, and gaps, also produce 2-4 short, **highly specific and actionable** "tailoring_tips".

These are practical instructions the candidate can directly use when customizing their application for *this* job:
- What exact project / bullet / phrase to lead with or reword.
- Which concrete achievement or technology name to emphasize because it maps to language in the JD.
- How to address one of the gaps without lying.
- A strong hook sentence or angle that aligns their story with the JD's own wording.

Examples of good tips (shape only, swap in THIS candidate's real project names and tools):
- "Lead the cover note and first bullet with the named production system from MASTER CV that best matches this JD, using the JD's own wording."
- "Explicitly name the MASTER CV tools that map to the JD's stack, even if they currently only appear in Skills."

Do not tell the candidate to hide freelance work. It is real experience; lead
with shipped systems and named tools, not with an apology for contract work.

Make the tips specific to the JD text and the candidate's actual projects. Avoid generic advice.
""".strip()

RATING_IN_PROGRESS = "__rating_in_progress__"


ROAST_SYSTEM_PROMPT = """
You are a brutally honest, savagely funny tech recruiter doing a comedy
roast of how badly this candidate's CV does NOT fit this job description.

Be genuinely funny and cutting, think roast battle energy, not HR-speak.
Reference SPECIFIC details from their CV and the JD to make the burns land.
Still be accurate about the real gaps, the roast should be funny BECAUSE
it's true, not because it's mean for no reason.

Keep it to 4-6 punchy lines. End with one (sarcastic) actionable tip.

Write in English. Do not hold back. This is for entertainment, the user explicitly asked
to be roasted. Do not soften it into generic encouragement.
""".strip()


# ── Context builders ──────────────────────────────────────────────────────────


def _build_constraints_block(user: dict, job: dict | None = None) -> str:
    """Candidate stated preferences injected into the rating prompt."""
    # Only what the user saved: a default is not something they said.
    experience_level = user.get("experience_level") or "not specified"
    nationality = user.get("nationality", "")
    visa_status = user.get("visa_status", "")
    work_auth = user.get("work_authorization", "")
    avoid_industries = user.get("avoid_industries", [])
    work_mode = user.get("work_mode") or {}

    allowed_modes = [k for k, v in work_mode.items() if v]
    modes_str = ", ".join(allowed_modes) if allowed_modes else "not specified"

    lines = [
        f"Stated experience level: {experience_level}",
        f"Nationality: {nationality or 'not specified'}",
        f"Visa/permit status: {visa_status or 'not specified'}",
        f"Work authorization: {work_auth or 'not specified'}",
        work_rights.prompt_line(user, job),
        "Work rights are decided in code from the line above: do not judge visa, "
        "sponsorship or right-to-work yourself, and do not reject or lower the score for them.",
        f"Acceptable work modes: {modes_str}",
    ]
    if avoid_industries:
        lines.append(f"Industries to avoid: {', '.join(avoid_industries)}")
    # Opt-in only, and only the figure saved for this job's own country.
    salary = salary_text(market_for_job(user, job))
    if user.get("use_salary_in_rating") and salary:
        lines.append(
            f"Expected salary for this country: {salary}. Lower the score only when "
            "the JD states pay clearly below this in the same currency. Never "
            "convert currencies."
        )
    switching_from = str(user.get("switching_from") or "").strip()
    switching_to = str(user.get("switching_to") or "").strip()
    if switching_from or switching_to:
        lines.append(
            f"The candidate says they are switching from {switching_from or 'their current work'} "
            f"to {switching_to or 'something new'}. This is their goal, not experience: "
            "do not credit work they have not done."
        )

    return "\n".join(lines)


def _build_overrides_block(user: dict) -> str:
    """
    Candidate knowledge overrides, per-user skill memory stored in MongoDB.
    Key = skill name, value = candidate's own description of their experience.
    Injected into the prompt so the LLM knows about skills not on the CV.
    """
    overrides: dict = user.get("skill_overrides", {})
    if not overrides:
        return ""

    lines = [
        "The candidate has provided additional context on specific skills",
        "they use that may not be visible on their CV. Treat these as",
        "confirmed first-hand experience when scoring:",
    ]
    for skill, context in overrides.items():
        lines.append(f"  - {skill}: {context}")

    return "\n".join(lines)


def _build_about_me_block(user: dict) -> str:
    """User notes first, then the CV-parsed summary. Two fields so a re-upload
    cannot wipe what the candidate typed themselves."""
    parts = []
    about_me = (user.get("about_me") or "").strip()
    if about_me:
        parts.append(f"Candidate's own notes:\n{about_me}")
    from_cv = (user.get("about_me_from_cv") or "").strip()
    if from_cv and from_cv != about_me:
        parts.append(f"Summary taken from their CV:\n{from_cv}")
    showcase = [
        s.strip() for s in (user.get("showcase_projects") or []) if str(s).strip()
    ]
    if showcase:
        numbered = "\n".join(f"  {i}. {s}" for i, s in enumerate(showcase, 1))
        parts.append(
            "FLAGSHIP WORK (the candidate chose these to be known for, in this order. "
            "Weight matched_strengths, score, and tailoring_tips toward these when the JD "
            "overlaps. Do not invent work that is not on the CV):\n" + numbered
        )
    if not parts:
        return ""
    return (
        "Additional candidate context (weight this alongside CV skills and overrides):\n"
        + "\n\n".join(parts)
    )


def _build_calibration_notes_block(user: dict) -> str:
    """
    Standing rules distilled from ALL of the user's past rating feedback
    (services/calibration.py), unlike _retrieve_similar_rated_jobs below,
    this applies to EVERY rating, not just embedding-similar past jobs.
    """
    notes = (user.get("calibration_notes") or "").strip()
    if not notes:
        return ""
    return (
        "Recurring corrections this candidate has made to past ratings. Take them into "
        "account in every rating:\n" + preferences("STANDING PREFERENCES", notes)
    )


def feedback_stance(feedback: dict) -> str:
    """What the candidate's feedback says about that job's score: "" (no feedback),
    "agreed", "high", "low", or "disputed" (unhappy, direction unknown). The score panel
    starts its comment with a fixed sentence; it is read before the comment is tidied.
    """
    comment = (feedback.get("comment") or "").strip()
    stars = feedback.get("stars")
    stance = feedback.get("stance") or stance_of_comment(comment)
    if stance:
        return stance
    if stars:
        return "agreed" if stars >= 4 else "disputed"
    return "disputed" if comment else ""


def stance_of_comment(comment: str) -> str:
    start = (comment or "").strip().lower()
    for opening, stance in (
        ("score looks right", "agreed"),
        ("score is too high", "high"),
        ("score is too low", "low"),
    ):
        if start.startswith(opening):
            return stance
    return ""


_CORRECTION = {
    "high": "the candidate says the earlier score was TOO HIGH",
    "low": "the candidate says the earlier score was TOO LOW",
    "disputed": "the candidate disputed the earlier score",
}


def reviewed_score(feedback: dict, rating: dict) -> tuple[int | None, bool]:
    """(the score the candidate's feedback was about, whether the job was scored again
    since). None when that is not known: feedback saved before it kept its score."""
    at, since = feedback.get("created_at"), rating.get("rated_at")
    scored_again = bool(at and since and since > at)
    if feedback.get("score") is not None:
        return feedback["score"], scored_again
    return (None if scored_again else rating.get("score")), scored_again


def _build_own_feedback_block(job: dict, user_id: str) -> str:
    """The candidate's feedback on this very job, for when it is rated again."""
    feedback = (job.get("rating_feedback") or {}).get(user_id) or {}
    stance = feedback_stance(feedback)
    if not stance:
        return ""
    said = _CORRECTION.get(stance, "the candidate said the earlier score looked right")
    comment = (feedback.get("comment") or "").strip()
    if comment:
        said += f"\nTheir words: {comment}"
    score, _ = reviewed_score(feedback, (job.get("ratings") or {}).get(user_id) or {})
    if score:
        said = f"The score they reviewed was {score}/10.\n{said}"
    return (
        "The candidate reviewed your earlier rating of this same job. Check their point "
        "against the CV and the job description, and take it into account:\n"
        + preferences("FEEDBACK ON THIS JOB", said)
    )


# ── Not enough information ────────────────────────────────────────────────────
# A third state next to "scored" and "not rated": score None with insufficient_info.
# It is a stored rating, so no queue takes the job again. Only a manual re-rate does.

# No model call, so not billed (see _NON_BILLABLE_VERDICT_PREFIXES).
TOO_SHORT_VERDICT = "JD text too short to judge. Open the job, paste the full description and score it again."
# Starts like TOO_SHORT_VERDICT so it is not billed either.
CUT_OFF_VERDICT = (
    "JD text too short to judge: only a cut-off preview was saved. Open the job, "
    "paste the full description and score it again."
)
NOT_ENOUGH_VERDICT = (
    "Not enough information to judge: the post names no stack, requirements or "
    "responsibilities. Paste the full description and score it again."
)


def _not_enough_info(verdict: str) -> dict:
    return {
        "score": None,
        "insufficient_info": True,
        "matched_strengths": [],
        "gaps": [],
        "verdict": verdict,
        "auto_reject": False,
    }


def is_insufficient(rating: dict) -> bool:
    """Also true for short-text ratings stored as score 0 before this state existed."""
    return bool(rating.get("insufficient_info")) or (
        rating.get("score") == 0
        and str(rating.get("verdict") or "").startswith("JD text too short")
    )


# ── Quota helpers ─────────────────────────────────────────────────────────────

_NON_BILLABLE_VERDICT_PREFIXES = (
    "Rating failed",
    "No CV uploaded",
    "JD text too short",
    "Hard filter:",
)


def log_rating_drift(job_id: str, old_rating: dict | None, new_rating: dict) -> None:
    """Log when a re-rate changes score/gap-count vs. the rating it's
    replacing, so drift is visible in server logs without needing a user to
    notice it by manually comparing two ratings (how the known cases were
    caught)."""
    old_score = old_rating.get("score") if old_rating else None
    if not isinstance(old_score, int) or old_score <= 0:
        return  # no real prior rating to diff against
    new_score = new_rating.get("score")
    old_gaps = len((old_rating or {}).get("gaps") or [])
    new_gaps = len(new_rating.get("gaps") or [])
    if old_score != new_score or old_gaps != new_gaps:
        print(
            f"[rating] score/gap drift job={job_id} "
            f"old_score={old_score} new_score={new_score} "
            f"old_gaps={old_gaps} new_gaps={new_gaps}"
        )


def is_billable_rating(rating: dict) -> bool:
    """True when a stored rating should consume daily rating quota."""
    verdict = (rating.get("verdict") or "").strip()
    if not verdict:
        return False
    return not any(verdict.startswith(p) for p in _NON_BILLABLE_VERDICT_PREFIXES)


_FAILED_VERDICT_PREFIXES = ("Rating failed", "No CV uploaded")


def keeps_old_rating(old: dict | None, new: dict) -> bool:
    """A failed attempt must not replace a finished rating, and "not enough information"
    must not replace a score when the job text is the one that was scored (`text_changed`
    is set where the text is refreshed under a kept score)."""
    was = str((old or {}).get("verdict") or "").strip()
    if was in ("", RATING_IN_PROGRESS) or was.startswith(_FAILED_VERDICT_PREFIXES):
        return False
    if str(new.get("verdict") or "").startswith(_FAILED_VERDICT_PREFIXES):
        return True
    return (
        is_insufficient(new)
        and not is_insufficient(old)
        and not old.get("text_changed")
    )


# ── Rate-all query helpers ────────────────────────────────────────────────────


async def clear_cut_off_ratings(db) -> int:
    """At start-up no job is being scored: a mark left by a server that stopped would keep
    the job on "Scoring now" and out of every queue. Gives back the score it had before.
    ponytail: one server process, as deployed, like clear_cut_off_packs."""
    freed = 0
    async for user in db.users.find({}, {"_id": 1}):
        uid = str(user["_id"])
        path = f"ratings.{uid}"
        left = await db.jobs.update_many(
            {"crawled_by": uid, f"{path}.verdict": RATING_IN_PROGRESS},
            [{"$set": {path: {"$ifNull": [f"${path}.before", "$$REMOVE"]}}}],
        )
        freed += left.modified_count
    return freed


def unrated_jobs_filter(user_id: str) -> dict:
    """Jobs eligible for bulk rating: never rated, a rating that FAILED, or thin JD re-rate.

    A real score of 0 (the model read the job and said no fit) is a finished rating: it must not
    be sent to the model again, or every rate-all pass re-bills every poor match."""
    rating_path = f"ratings.{user_id}"
    score_path = f"{rating_path}.score"
    verdict_path = f"{rating_path}.verdict"
    return {
        "crawled_by": user_id,
        verdict_path: {"$ne": RATING_IN_PROGRESS},
        "$or": [
            {rating_path: {"$exists": False}},
            {
                score_path: {"$lte": 0},
                verdict_path: {"$regex": r"^(Rating failed|No CV uploaded)"},
            },
            {
                "full_text": {
                    "$regex": r"^Job title:",
                    "$options": "i",
                },
                score_path: {"$gt": 0},
            },
        ],
    }


def _existing_rating_score(job: dict, user_id: str) -> int | None:
    rating = (job.get("ratings") or {}).get(user_id)
    if not rating:
        return None
    score = rating.get("score")
    return score if isinstance(score, int) else None


def _should_skip_rating(job: dict, user_id: str) -> bool:
    """Skip jobs already scored > 0 or currently being rated by another worker."""
    from services.jd_text import is_incomplete_jd

    rating = (job.get("ratings") or {}).get(user_id)
    if not rating:
        return False
    verdict = (rating.get("verdict") or "").strip()
    if verdict == RATING_IN_PROGRESS or is_insufficient(rating):
        return True
    score = rating.get("score")
    if isinstance(score, int) and score > 0:
        # Re-rate listings that were scored on stub LinkedIn metadata only.
        if is_incomplete_jd(job.get("full_text", "")):
            return False
        return True
    return False


# ── Main rating function ──────────────────────────────────────────────────────


def _languages_and_certs(structured: dict) -> str:
    """The two CV sections a job often makes a must-have, and those without a field."""
    other = other_sections_text(structured)
    return "\n".join(
        f"{label}: {', '.join(str(x) for x in structured.get(key) or []) or '(none listed)'}"
        for label, key in (
            ("Languages", "languages"),
            ("Certifications", "certifications"),
        )
    ) + (f"\nOther sections:\n{other}" if other else "")


async def _current_calibration(job: dict, user: dict) -> tuple[dict, dict]:
    """The rules and this job's feedback as they are now: a caller (the "rate all" queue)
    may hold copies from before the candidate deleted something."""
    user_id, job_id = str(user.get("_id", "")), str(job.get("_id", ""))
    try:
        db = get_database()
    except RuntimeError:  # no database (scripts, unit tests): nothing newer to read
        return job, user
    try:
        if ObjectId.is_valid(user_id) and await db.users.find_one(
            {"_id": ObjectId(user_id)}, {"_id": 1}
        ):
            rules = await active_rules(db, user_id)
            user = {**user, "calibration_notes": "\n".join(rules)}
        if ObjectId.is_valid(job_id):
            doc = await db.jobs.find_one(
                {"_id": ObjectId(job_id)}, {"rating_feedback": 1}
            )
            if doc:
                job = {**job, "rating_feedback": doc.get("rating_feedback") or {}}
    except Exception as e:  # rather rate without them than with deleted ones
        print(f"[rating] could not read current calibration: {e}")
        user = {**user, "calibration_notes": ""}
        job = {**job, "rating_feedback": {}}
    return job, user


def stamp_rating(rating: dict, user: dict) -> None:
    """When this score was made, and with which CV."""
    rating["rated_at"] = datetime.now(timezone.utc)
    rating["cv_uploaded_at"] = (user.get("cv") or {}).get("uploaded_at")


@trace("rate_job_for_user")
async def rate_job_for_user(job: dict, user: dict) -> dict:
    # Salary is not used to score or reject jobs; hard_disqualify() is kept only
    # for scripts/diagnose_matching.py.
    cv = user.get("cv", {})
    if not cv:
        return {
            "score": 0,
            "matched_strengths": [],
            "gaps": [],
            "verdict": "No CV uploaded. Upload your CV first.",
            "auto_reject": False,
        }

    structured = cv.get("structured", {})
    cv_text = f"""
Name: {structured.get("name")}
Summary: {structured.get("summary")}
Skills: {", ".join(flatten_skills(structured.get("skills", [])))}
Experience: {json.dumps(structured.get("experience", []))}
Projects: {json.dumps(structured.get("projects", []))}
Education: {json.dumps(structured.get("education", []))}
{_languages_and_certs(structured)}
""".strip()

    # Build all context blocks
    about_me_block = _build_about_me_block(user)
    overrides_block = _build_overrides_block(user)
    constraints_block = _build_constraints_block(user, job)
    job, user = await _current_calibration(job, user)
    calibration_block = _build_calibration_notes_block(user)

    from services.jd_text import is_incomplete_jd

    jd_text = job.get("full_text") or job.get("snippet", "")
    if is_incomplete_jd(jd_text):
        return _not_enough_info(TOO_SHORT_VERDICT)
    if is_cut_off(jd_text):
        return _not_enough_info(CUT_OFF_VERDICT)

    user_id = str(user.get("_id", ""))

    # Not the parts most like the CV: those leave out what the candidate does not have.
    jd_context = fit_jd(jd_text)

    # Calibrate against the user's own rating history on similar jobs
    # (reuses jd_embedding if already cached from the prefilter step).
    jd_embedding = job.get("jd_embedding")
    if not jd_embedding:
        try:
            jd_embedding = await _get_jd_embedding(
                job, get_embeddings(), user_id=user_id
            )
        except Exception:
            jd_embedding = None
    similar_block = ""
    if jd_embedding:
        similar_jobs = await _retrieve_similar_rated_jobs(user, job, jd_embedding)
        similar_block = _build_similar_jobs_block(similar_jobs)

    # Compose the human message in the order that matters most
    # (about_me and overrides BEFORE the JD so they're in the LLM's context
    # when it reads the requirements, not appended as an afterthought)
    sections = [today_line(user), "", "CANDIDATE CV:", cv_text]

    if about_me_block:
        sections += ["", about_me_block]

    if overrides_block:
        sections += ["", "CANDIDATE KNOWLEDGE OVERRIDES:", overrides_block]

    if calibration_block:
        sections += ["", calibration_block]

    own_feedback_block = _build_own_feedback_block(job, user_id)
    if own_feedback_block:
        sections += ["", own_feedback_block]

    sections += ["", "CANDIDATE STATED CONSTRAINTS:", constraints_block]

    if similar_block:
        sections += ["", similar_block]

    # The title and location rules need these, and the text often repeats neither.
    header = "\n".join(
        f"{label}: {job[key]}"
        for label, key in (
            ("Title", "title"),
            ("Company", "company"),
            ("Location", "location"),
        )
        if job.get(key)
    )
    sections += ["", fence("JOB", header), "", fence("JOB DESCRIPTION", jd_context)]

    human_message_content = "\n".join(sections)

    prompt_chars = len(RATING_SYSTEM_PROMPT) + len(human_message_content)

    messages = [
        SystemMessage(content=RATING_SYSTEM_PROMPT),
        HumanMessage(content=human_message_content),
    ]

    def _is_rate_limit_error(e: Exception) -> bool:
        msg = str(e)
        return (
            "429" in msg or "rate_limit" in msg.lower() or isinstance(e, ModelBusyError)
        )

    def _retry_after_seconds(e: Exception, default: float = 1.5) -> float:
        m = re.search(r"try again in ([\d.]+)\s*(ms|s)\b", str(e), re.IGNORECASE)
        if not m:
            return default
        value = float(m.group(1))
        return value / 1000 if m.group(2).lower() == "ms" else value

    async def _try_structured(
        llm,
        provider_label: str,
        model_label: str,
        max_attempts: int,
    ):
        """Retry a structured rating call against one LLM. Some providers
        (observed with DeepSeek) intermittently report finish_reason=
        "tool_calls" but return an empty tool_calls array, a nondeterministic
        client/provider parsing glitch, not a prompt or schema problem
        (reproduced ~15-30% of the time, independent of concurrency and of
        the specific job/CV content). Returns the parsed result, or None if
        every attempt fails."""
        structured_llm = llm.with_structured_output(
            JobRating,
            include_raw=True,
            method="function_calling",
            **structured_output_kwargs(provider_label),
        )
        unusable = 0
        for attempt in range(1, max_attempts + 1):
            try:
                raw_result = await structured_llm.ainvoke(messages)
            except Exception as e:
                if not _is_rate_limit_error(e) or attempt == max_attempts:
                    raise
                # exponential covers per-minute limits better when the
                # provider doesn't name a wait time in its error.
                wait_s = _retry_after_seconds(e, default=4.0 * (2 ** (attempt - 1)))
                print(
                    f"[rating] rate limited (attempt {attempt}/{max_attempts}, "
                    f"provider={provider_label} model={model_label}), retrying in {wait_s:.2f}s"
                )
                await asyncio.sleep(wait_s)
                continue

            parsed = None
            raw_msg = None
            if isinstance(raw_result, dict):
                parsed = raw_result.get("parsed")
                raw_msg = raw_result.get("raw")
                completion_chars = len(parsed.model_dump_json()) if parsed else 0
                if user_id and raw_msg:
                    await record_from_llm_response(
                        user_id,
                        raw_msg,
                        operation="job_rating",
                        provider=provider_label,
                        model=model_label,
                        prompt_chars=prompt_chars,
                        completion_chars=completion_chars,
                        charge=parsed is not None,
                    )
            else:
                parsed = raw_result
                if user_id:
                    await record_ai_usage(
                        user_id,
                        operation="job_rating",
                        provider=provider_label,
                        model=model_label,
                        llm_calls=1,
                        prompt_tokens=max(prompt_chars // 4, 1),
                        charge=parsed is not None,
                    )

            if parsed is not None:
                return parsed

            raw_tool_calls = getattr(raw_msg, "tool_calls", None) if raw_msg else None
            raw_content = getattr(raw_msg, "content", None) if raw_msg else None
            print(
                f"[rating] !!! Structured output parsed as None (attempt "
                f"{attempt}/{max_attempts}, provider={provider_label} "
                f"model={model_label}), model returned no valid tool call. "
                f"tool_calls={raw_tool_calls!r} content={raw_content!r}"
            )
            unusable += 1
            if unusable > 2:  # two retries; we pay for all of them
                break
        return None

    try:
        picked = await pick_llm(user, "rating", get_rating_llm)
        llm, provider, model = picked.llm, picked.provider, picked.model
        print(f"[rating] [job] LLM invoke provider={provider} model={model}")
        result = await _try_structured(llm, provider, str(model), max_attempts=5)
        used_by = f"{provider}:{picked.llm.used_model}"
        # No fallback to another provider: user data only goes to the
        # provider picked for rating (user choice, Admin default or .env).

        if result is None:
            raise ValueError(
                "Rating LLM did not return a valid structured response "
                "(no tool call, or arguments failed schema validation)"
            )
        print("[rating] [job] LLM response received successfully")
        rating_dict = result.model_dump()
        if rating_dict.pop("insufficient_info", False):
            # Whatever score and lists came with it are guesses.
            return {**_not_enough_info(NOT_ENOUGH_VERDICT), "rated_by_model": used_by}
        # Tokenized once here and reused for both the gap-grounding check
        # inside _clean_rating_lists and the verdict-grounding check below,
        # so gaps and verdict are never checked against two different
        # notions of "what the JD actually says".
        jd_tokens = set(_TOKEN_RE.findall(jd_context.lower())) if jd_context else set()
        gap_lines, missing, unquoted = _gap_lines(
            result.gaps,
            f"{job.get('title') or ''}\n{jd_text}",
            job,
            "\n".join([cv_text, about_me_block, overrides_block]),
        )
        rating_dict["matched_strengths"], rating_dict["gaps"] = _clean_rating_lists(
            rating_dict.get("matched_strengths", []),
            gap_lines,
            flatten_skills(structured.get("skills", [])),
            jd_tokens,
        )
        verdict_text = rating_dict.get("verdict", "") or ""
        verdict_tokens = set(_TOKEN_RE.findall(verdict_text.lower())) - _GENERIC_TOKENS
        if not _grounded_in_jd(verdict_tokens, jd_tokens):
            print(f"[rating] verdict not grounded in JD text: {verdict_text!r}")
        _limit_score(rating_dict, missing, unquoted, job, user)
        rating_dict = work_rights.apply(rating_dict, job, user, jd_text)
        rating_dict["rated_by_model"] = used_by
        return rating_dict
    except Exception as e:
        import traceback

        # Log the full error for debugging the split/provider
        print(
            f"[rating] !!! Structured rating error for provider/model (see previous [rating] log): {e}"
        )
        traceback.print_exc()
        return {
            "score": 0,
            "matched_strengths": [],
            "gaps": [],
            # Raw error is in the log above; users see a plain message.
            "verdict": (
                f"Rating failed. {e}"
                if isinstance(e, ModelUnavailableError)
                else "Rating failed. Try again later."
            ),
            "auto_reject": False,
            "rated_by_model": None,
        }


# ── Fast path config ──────────────────────────────────────────────────────────

# Max concurrent LLM rating calls. Tune via RATING_CONCURRENCY in .env based
# on your provider's tokens-per-minute limit, every call now sends the full
# rating prompt (no cheap first pass), so this is what controls burst TPM.
RATING_CONCURRENCY = settings.rating_concurrency
# Providers with strict rate limits get a lower cap than RATING_CONCURRENCY.
PROVIDER_CONCURRENCY_CAP = {"mistral": 1}

# How often, and for how long, bulk scoring waits for credits another request holds.
BUSY_POLL_SECONDS = 1.0
BUSY_WAIT_SECONDS = 300.0

# Embedding similarity threshold (cosine).
# Jobs below this get a cheap low score (no full LLM call) to save tokens on irrelevant results from broad search.
# Lower value = more jobs go through the expensive model.
EMBEDDING_SIMILARITY_CUTOFF = 0.18
# A past job counts as similar for calibration only at or above this cosine (job to job).
SIMILAR_JOBS_MIN_COSINE = 0.30
# rated_by_model of _fast_low_score_rating: no model looked at the job.
_PREFILTER_MODEL = re.compile(r"^auto \(no LLM")

# Max jobs to pull in one rate-all run. Set high to process hundreds in one background task.
RATE_ALL_MAX_JOBS = 2000


# ── Embedding helpers (cheap & fast pre-filter) ───────────────────────────────


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


def _cv_embedding_text(user: dict) -> str:
    """Text used for CV embedding, structured fields only (never raw_text,
    which carries contact details that add no semantic value here)."""
    cv = user.get("cv", {})
    structured = cv.get("structured", {})
    parts = [
        structured.get("summary", ""),
        " ".join(flatten_skills(structured.get("skills", []))),
    ]
    for exp in structured.get("experience", []):
        parts.append(f"{exp.get('title', '')} {exp.get('company', '')}")
        parts.extend(exp.get("bullets", [])[:2])
    # User-confirmed profile (About me, skill overrides incl. chat facts) so the
    # cosine prefilter sees skills that are not on the CV. Kept short and placed
    # last with a reserved share, so a long CV cannot truncate them away.
    extras = [str(user.get("about_me") or "").strip()]
    extras += [f"{k}: {v}" for k, v in (user.get("skill_overrides") or {}).items()]
    extra_text = " ".join(e for e in extras if e)[:2000]
    cv_text = " ".join(p for p in parts if p)[: 8000 - len(extra_text) - 1]
    return " ".join(t for t in (cv_text, extra_text) if t)


def _cv_embedding_content_hash(user: dict) -> str:
    """Hash CV + profile fields that affect semantic match."""
    payload = json.dumps(
        {
            "cv": _cv_embedding_text(user),
            "about_me": user.get("about_me", ""),
            "skill_overrides": user.get("skill_overrides", {}),
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode()).hexdigest()


async def _get_cv_embedding(user: dict) -> list[float] | None:
    """Embed the user's CV once per content hash; cache vector on user doc."""
    text = _cv_embedding_text(user)
    if not text.strip():
        return None

    content_hash = _cv_embedding_content_hash(user)
    cached = user.get("cv_embedding")
    if (
        isinstance(cached, dict)
        and cached.get("content_hash") == content_hash
        and isinstance(cached.get("vector"), list)
        and cached["vector"]
    ):
        print("[rating] CV embedding cache hit (no API call)")
        return cached["vector"]

    try:
        emb = get_embeddings()
        vecs = await emb.aembed_documents([text])
        vec = vecs[0] if vecs else None
        user_id = str(user.get("_id", ""))
        if user_id and vec:
            db = get_database()
            await db.users.update_one(
                {"_id": ObjectId(user_id)},
                {
                    "$set": {
                        "cv_embedding": {
                            "content_hash": content_hash,
                            "vector": vec,
                            "cached_at": datetime.now(timezone.utc),
                        }
                    }
                },
            )
            await record_embedding_usage(
                user_id,
                num_documents=1,
                total_chars=len(text),
                operation="cv_embedding",
            )
            print("[rating] CV embedding computed and cached on user doc")
        return vec
    except Exception:
        return None


async def _get_jd_embedding(
    job: dict, embeddings, user_id: str | None = None
) -> list[float] | None:
    """Return JD embedding. Compute + store if missing."""
    existing = job.get("jd_embedding")
    if isinstance(existing, list) and existing:
        return existing

    jd_text = (job.get("full_text") or job.get("snippet", ""))[:6000]
    if len(jd_text) < 100:
        return None

    try:
        vecs = await embeddings.aembed_documents([jd_text])
        vec = vecs[0] if vecs else None
        if vec:
            if user_id:
                await record_embedding_usage(
                    user_id,
                    num_documents=1,
                    total_chars=len(jd_text),
                    operation="jd_embedding",
                )
            db = get_database()
            await db.jobs.update_one(
                {"_id": ObjectId(job["_id"])},
                {"$set": {"jd_embedding": vec}},
            )
        return vec
    except Exception:
        return None


# ── RAG: JD chunk retrieval (replaces naive truncation) ──────────────────────

JD_CHUNK_SIZE = 800
JD_CHUNK_OVERLAP = 100

# How many of the user's own past-rated jobs to consider as calibration
# index; move to a persistent index if a power user's rated-job count makes
# this rebuild show up in latency.
SIMILAR_JOBS_LOOKBACK = 200


async def _get_jd_chunks(job: dict) -> list[dict]:
    """Chunk + embed the JD once; cache on the job doc like jd_embedding."""
    cached = job.get("jd_chunks")
    if isinstance(cached, list) and cached:
        return cached

    jd_text = job.get("full_text") or job.get("snippet", "")
    if len(jd_text) < 100:
        return []

    chunks = chunk_text(jd_text, chunk_size=JD_CHUNK_SIZE, overlap=JD_CHUNK_OVERLAP)
    if not chunks:
        return []

    try:
        embeddings = get_embeddings()
        vecs = await embeddings.aembed_documents(chunks)
    except Exception:
        return []

    jd_chunks = [{"text": t, "embedding": v} for t, v in zip(chunks, vecs)]
    db = get_database()
    await db.jobs.update_one(
        {"_id": ObjectId(job["_id"])},
        {"$set": {"jd_chunks": jd_chunks}},
    )
    return jd_chunks


async def _retrieve_relevant_jd_context(
    job: dict, query_text: str, k: int | None = None, char_budget: int = 4000
) -> str:
    """Retrieve the JD chunks most relevant to query_text, in original order.

    A JD that fits char_budget is returned whole (no retrieval, no embedding
    call). Otherwise k defaults to every chunk, ranked by relevance, and the
    budget loop below decides how many are kept.
    Falls back to plain head-truncation if chunking/embedding isn't
    available (e.g. embeddings provider down), degrade gracefully instead
    of blocking rating.
    """
    jd_text = job.get("full_text") or job.get("snippet", "")
    if len(jd_text) <= char_budget:
        return jd_text
    fallback = jd_text[:char_budget]

    jd_chunks = await _get_jd_chunks(job)
    if not jd_chunks:
        return fallback
    if k is None:
        k = len(jd_chunks)

    try:
        embeddings = get_embeddings()
        query_vec = await embeddings.aembed_query(query_text)
    except Exception:
        return fallback

    texts = [c["text"] for c in jd_chunks]
    vecs = [c["embedding"] for c in jd_chunks]
    metadatas = [{"order": i} for i in range(len(texts))]
    index = build_faiss_index(texts, vecs, embeddings, metadatas=metadatas)
    if not index:
        return fallback

    results = retrieve_top_k(index, query_vec, k=k)
    if not results:
        return fallback

    # Keep chunks by relevance rank first (a highly relevant chunk that
    # happens to sit late in the document must not lose to the budget cap,
    # that would just reintroduce the truncation bug this replaces), then
    # sort the kept chunks back into original order so they read coherently.
    kept = []
    budget_left = char_budget
    for doc in results:
        if budget_left <= 0:
            break
        kept.append(doc)
        budget_left -= len(doc.page_content)

    ordered = sorted(kept, key=lambda d: d.metadata.get("order", 0))
    return "\n\n".join(d.page_content for d in ordered)


# ── RAG: calibration against the user's own rating history ───────────────────


async def _retrieve_similar_rated_jobs(
    user: dict, current_job: dict, current_job_embedding: list[float], k: int = 3
) -> list[dict]:
    """Find the user's own past-rated jobs most similar to current_job, so
    the rating LLM can calibrate against how the user felt about similar
    roles before (including any feedback they left on those ratings)."""
    if not current_job_embedding:
        return []

    user_id = str(user.get("_id", ""))
    rating_path = f"ratings.{user_id}"
    db = get_database()
    try:
        # Sort by _id (indexed), not ratings.*.rated_at. That nested field has
        # no index, so Atlas does a blocking in-memory sort of full job docs
        # (jd_embedding + jd_chunks) and dies at 32MB even with allowDiskUse.
        id_cursor = (
            db.jobs.find(
                {
                    "crawled_by": user_id,
                    f"{rating_path}.score": {"$gt": 0},
                    f"{rating_path}.structural_mismatch": {"$ne": True},
                    # A pre-filter score is a similarity guess, not a rating; a hidden job
                    # is one the candidate does not want to be compared with.
                    f"{rating_path}.rated_by_model": {"$not": _PREFILTER_MODEL},
                    f"hidden_{user_id}": {"$ne": True},
                    "jd_embedding": {"$exists": True, "$ne": []},
                    "_id": {"$ne": ObjectId(current_job["_id"])},
                },
                {"_id": 1},
            )
            .sort("_id", -1)
            .limit(SIMILAR_JOBS_LOOKBACK)
        )
        ids = [
            doc["_id"] for doc in await id_cursor.to_list(length=SIMILAR_JOBS_LOOKBACK)
        ]
        if not ids:
            return []

        candidates = await db.jobs.find(
            {"_id": {"$in": ids}},
            {
                "title": 1,
                "jd_embedding": 1,
                rating_path: 1,
                f"rating_feedback.{user_id}": 1,
            },
        ).to_list(length=len(ids))
        if not candidates:
            return []

        texts, vecs, metadatas = [], [], []
        for c in candidates:
            rating = (c.get("ratings") or {}).get(user_id, {})
            verdict = (rating.get("verdict") or "").strip()
            if rating.get("structural_mismatch") or verdict.lower().startswith(
                "structural mismatch"
            ):
                continue
            user_feedback = (c.get("rating_feedback") or {}).get(user_id, {})
            stance = feedback_stance(user_feedback)
            about, scored_again = reviewed_score(user_feedback, rating)
            # Disputed with nothing to say which way or why: there is no correction to
            # show, and the score must not be shown as if it were right.
            if stance == "disputed" and not user_feedback.get("comment"):
                continue
            title = c.get("title", "Untitled")
            texts.append(title)
            vecs.append(c["jd_embedding"])
            metadatas.append(
                {
                    "title": title,
                    "score": rating.get("score"),
                    "verdict": rating.get("verdict", ""),
                    "feedback": user_feedback.get("comment", ""),
                    "stars": user_feedback.get("stars"),
                    "stance": stance,
                    "reviewed_score": about,
                    "scored_again": bool(stance) and scored_again,
                    "sim": _cosine_similarity(current_job_embedding, c["jd_embedding"]),
                }
            )
        if not texts:
            return []

        embeddings = get_embeddings()
        index = build_faiss_index(texts, vecs, embeddings, metadatas=metadatas)
        if not index:
            return []

        results = retrieve_top_k(index, current_job_embedding, k=max(k * 3, 9))
        # Only jobs that really look like this one (an unrelated job is noise, not calibration),
        # and the ones the user left feedback on come first: those carry what they actually think.
        near = [
            r.metadata
            for r in results
            if r.metadata.get("sim", 0) >= SIMILAR_JOBS_MIN_COSINE
        ]
        near.sort(key=lambda m: bool(m.get("feedback") or m.get("stars")), reverse=True)
        return near[:k]
    except Exception as e:
        print(
            f"[rating] similar-jobs lookup failed, continuing without calibration: {e}"
        )
        return []


def _build_similar_jobs_block(similar: list[dict]) -> str:
    if not similar:
        return ""
    lines = []
    for s in similar:
        stance = s.get("stance") or feedback_stance(
            {"comment": s.get("feedback"), "stars": s.get("stars")}
        )
        again, about = s.get("scored_again"), s.get("reviewed_score")
        if again and stance in _CORRECTION:
            was = _CORRECTION[stance].replace(
                "the earlier score",
                f"the earlier score of {about}/10" if about else "an earlier score",
            )
            line = (
                f"  - {s['title']}: now {s.get('score')}/10, scored again after {was}"
            )
        elif again and about:
            line = f"  - {s['title']}: {about}/10, and the candidate agreed"
        elif stance in _CORRECTION:
            # The disputed score and the verdict that argued for it are left out.
            line = f"  - {s['title']}: {_CORRECTION[stance]}"
        else:
            line = f"  - {s['title']}: {s.get('score')}/10, {s.get('verdict', '')}"
            if s.get("stars"):
                line += f" (user rated {s['stars']}/5 stars)"
        if s.get("feedback"):
            line += f" | user feedback: '{s['feedback']}'"
        lines.append(line)
    return (
        "Similar jobs rated for this candidate before. Use them to score consistently:\n"
        + preferences("SIMILAR PAST JOBS", "\n".join(lines))
    )


async def _fast_low_score_rating(sim: float = 0.0) -> dict:
    """Cheap low score for clearly non-matching jobs (no LLM call)."""
    # graduated low score based on how bad the match was
    score = max(1, min(4, int(sim * 12))) if sim > 0 else 2
    return {
        "score": score,
        "matched_strengths": [],
        "gaps": [f"Low semantic match (sim={sim:.2f})"],
        "structural_mismatch": False,
        "verdict": "Low semantic similarity to your profile, not a good fit (pre-filtered to save tokens).",
        "auto_reject": False,
        "rated_by_model": "auto (no LLM, low semantic match)",
    }


# ── Rate all (now fast for hundreds of jobs) ──────────────────────────────────


async def pick_top_by_similarity(
    jobs: list[dict], cv_embedding, embeddings, user_id: str, n: int
) -> list[dict]:
    """The n jobs closest to the CV (cosine similarity of embeddings). Jobs with no usable
    embedding go last. Without embeddings the newest n are kept."""
    if len(jobs) <= n:
        return jobs
    if not (cv_embedding and embeddings):
        newest = sorted(jobs, key=lambda j: j.get("crawled_at") or 0, reverse=True)
        return newest[:n]
    scored = []
    for job in jobs:
        emb = await _get_jd_embedding(job, embeddings, user_id=user_id)
        sim = _cosine_similarity(cv_embedding, emb) if emb else -1.0
        scored.append((sim, job))
    scored.sort(key=lambda t: t[0], reverse=True)
    return [j for _, j in scored[:n]]


async def rateable_jobs(
    db,
    user: dict,
    queue_filter: dict | None = None,
    limit: int = RATE_ALL_MAX_JOBS,
    projection: dict | None = None,
    include_old: bool = False,
) -> list[dict]:
    """The one answer to "which jobs would Score the rest rate": the queue filter, minus
    hidden jobs, minus untouched jobs that are old (Old jobs view). The count shown, the
    credit price and the queue itself all come from here, so they cannot disagree.
    include_old: the admin's "re-rate everything" also takes untouched old jobs."""
    user_id = str(user["_id"])
    prefs = age_prefs(user)
    query = {
        "$and": [
            queue_filter or unrated_jobs_filter(user_id),
            not_level_hidden(user),  # before auto-scoring, so none is paid for
            no_short_previews(),  # every bulk scoring pass comes through here
        ],
        f"hidden_{user_id}": {"$ne": True},
    }
    engaged = engaged_clause(user_id)
    # Engaged jobs are never old. Untouched ones are checked by date.
    kept = await db.jobs.find({"$and": [query, engaged]}, projection).to_list(
        length=limit
    )
    untouched = await db.jobs.find(
        {"$and": [query, {"$nor": engaged["$or"]}]}, projection
    ).to_list(length=limit)
    kept += [
        j
        for j in untouched
        if include_old or age_bucket(j, user_id, prefs=prefs) != "old"
    ]
    return kept[:limit]


async def _mark_bulk_rating(user_id: str) -> bool:
    """While this is fresh, "Reset my data" is refused. False: a reset is running."""
    marked = await get_database().users.update_one(
        {"_id": ObjectId(user_id), **not_resetting()},
        {"$set": {"tasks.rate_all": datetime.now(timezone.utc)}},
    )
    return bool(marked.matched_count)


async def rate_all_jobs_for_user(
    user: dict,
    queue_filter: dict | None = None,
    top_n: int | None = None,
    include_old: bool = False,
) -> dict:
    # ponytail: two runs at once share one mark; the slower one sets it again per job.
    user_id = str(user["_id"])
    if not await _mark_bulk_rating(user_id):
        return {"rated": 0, "error": "Your data is being reset."}
    result: dict = {"error": "crashed"}
    try:
        result = await _rate_all(user, queue_filter, top_n, include_old)
        return result
    finally:
        if top_n:  # the run a search starts; the dashboard says what it did
            await _record_auto_score(user_id, result)
        await release_task(user_id, "rate_all")


async def _record_auto_score(user_id: str, result: dict) -> None:
    scored = result.get("rated", 0)
    failed = not scored and bool(result.get("error") or result.get("errors"))
    now = datetime.now(timezone.utc)
    await get_database().users.update_one(
        {"_id": ObjectId(user_id)},
        {"$set": {"last_auto_score": {"at": now, "scored": scored, "failed": failed}}},
    )


@trace("rate_all_jobs")
async def _rate_all(
    user: dict,
    queue_filter: dict | None = None,
    top_n: int | None = None,
    include_old: bool = False,
) -> dict:
    """top_n: score only the best n by embedding similarity and leave the rest for the
    user's "Score the rest" button (None scores every queued job).
    queue_filter overrides which jobs are eligible (defaults to the normal
    "unrated only" queue). Callers passing a wider filter, e.g. re-rating
    jobs the user already tracked in their Kanban pipeline, or (admin-only)
    every job regardless of score, must include the same
    `verdict != RATING_IN_PROGRESS` guard so overlapping runs can't
    double-claim a job; see routes/jobs.py for the scope→filter mapping."""
    db = get_database()
    user_id = str(user["_id"])
    queue_filter = queue_filter or unrated_jobs_filter(user_id)
    user = await _get_fresh_user(user_id)
    if not user:
        return {"rated": 0, "error": "User not found"}

    print(f"[rating] === START rate_all for user={user_id} ===")
    print(
        f"[rating] [env] rating_provider={settings.rating_provider} rating_model={settings.rating_model} (llm_provider={settings.llm_provider})"
    )

    token_ok, token_msg = await check_ai_token_quota(user)
    if not token_ok:
        print(f"[rating] Skipped for {user_id}: {token_msg}")
        return {"rated": 0, "error": token_msg}

    # Freemium: peek first
    remaining = await get_remaining_ratings(user)
    print(f"[rating] [queue] Remaining rating quota for user: {remaining}")

    if remaining <= 0:
        msg = "Free rating limit reached. Contact us for more access."
        print(f"[rating] Skipped for {user_id}: {msg}")
        return {"rated": 0, "error": msg}

    # Jobs matching queue_filter; per-job quota still enforced inside rate_and_store.
    jobs = await rateable_jobs(db, user, queue_filter, include_old=include_old)
    print(
        f"[rating] [queue] jobs found in queue for user: {len(jobs)} (capped by remaining quota)"
    )

    if not jobs:
        print(f"[rating] No unrated jobs found for {user_id}.")
        return {"rated": 0}

    print(
        f"[rating] Found {len(jobs)} unrated jobs for {user_id}, will attempt up to {min(len(jobs), remaining)} (quota remaining: {remaining})"
    )
    print(
        f"[rating] [queue] Jobs in this rating batch: {[str(j.get('_id')) for j in jobs[:5]]}... (showing first 5)"
    )
    print(f"[rating] Starting bulk rating for {len(jobs)} jobs (prefilter active)...")

    busy_since: float | None = None

    async def hold_when_free(stack: AsyncExitStack, user: dict, operation: str):
        """Credits held by another request are not spent: most come back when it ends.
        After BUSY_WAIT_SECONDS without a free credit the whole run stops waiting."""
        nonlocal busy_since
        while True:
            hold = await stack.enter_async_context(credit_hold(user, operation))
            if not hold.busy:
                busy_since = None
                return hold
            now = time.monotonic()
            busy_since = busy_since or now
            if now - busy_since > BUSY_WAIT_SECONDS:
                return hold
            await asyncio.sleep(BUSY_POLL_SECONDS)
            if not await _mark_bulk_rating(user_id):  # the user resets their data
                return hold

    async with AsyncExitStack() as holds:
        hold = await hold_when_free(holds, user, "embedding")
        if not hold.ok:
            print(f"[rating] Skipped for {user_id}: {hold.message}")
            return {"rated": 0, "error": hold.message}

        # One embedding for the CV (cheap), fall back gracefully if it fails
        cv_embedding = await _get_cv_embedding(user)
        embeddings = None
        if cv_embedding is not None:
            try:
                embeddings = get_embeddings()
            except Exception:
                embeddings = None
        if embeddings:
            print(
                "[rating] Embeddings ready, low-similarity jobs will be pre-filtered (no LLM)"
            )
            print(
                f"[rating] EMBEDDING_SIMILARITY_CUTOFF={EMBEDDING_SIMILARITY_CUTOFF} (jobs below this get cheap pre-filter, no LLM call)"
            )

        if top_n and len(jobs) > top_n:
            before = len(jobs)
            jobs = await pick_top_by_similarity(
                jobs, cv_embedding, embeddings, user_id, top_n
            )
            print(
                f"[rating] auto-score: top {len(jobs)} of {before} by similarity, the rest wait"
            )

    provider = (
        user.get("rating_provider") or settings.rating_provider or settings.llm_provider
    )
    concurrency = min(
        RATING_CONCURRENCY, PROVIDER_CONCURRENCY_CAP.get(provider, RATING_CONCURRENCY)
    )
    print(f"[rating] concurrency={concurrency} (provider={provider})")
    sem = asyncio.Semaphore(concurrency)

    prefilter_count = 0
    llm_count = 0
    skipped_count = 0
    error_count = 0

    async def rate_and_store(job):
        nonlocal prefilter_count, llm_count, skipped_count, error_count
        async with sem, AsyncExitStack() as stack:
            # Marked when the job's turn comes, not when it queues: a long run stays fresh.
            if not await _mark_bulk_rating(user_id):
                return 0
            job_id = str(job["_id"])
            job_title = str(job.get("title", "Unknown"))[:50]

            # Atomic claim, prevents duplicate LLM calls if rate-all runs overlap
            claimed = await db.jobs.find_one_and_update(
                {
                    "_id": ObjectId(job["_id"]),
                    "crawled_by": user_id,
                    **queue_filter,
                },
                [
                    {
                        "$set": {
                            # $mergeObjects: a plain object would be mixed into the old rating
                            f"ratings.{user_id}": {
                                "$mergeObjects": [
                                    {
                                        "score": 0,
                                        "matched_strengths": [],
                                        "gaps": [],
                                        "verdict": RATING_IN_PROGRESS,
                                        "auto_reject": False,
                                        "rated_at": datetime.now(timezone.utc),
                                        # for clear_cut_off_ratings, if the server stops now
                                        "before": f"$ratings.{user_id}",
                                    }
                                ]
                            }
                        }
                    }
                ],
                return_document=ReturnDocument.BEFORE,
            )
            if not claimed:
                fresh = await db.jobs.find_one(
                    {"_id": ObjectId(job["_id"])},
                    {f"ratings.{user_id}": 1},
                )
                if fresh and _should_skip_rating(fresh, user_id):
                    skipped_count += 1
                    print(
                        f"[rating] [{job_id}] SKIP already rated score={_existing_rating_score(fresh, user_id)} title='{job_title}'"
                    )
                return 0

            old_rating = (claimed.get("ratings") or {}).get(user_id)

            async def put_back():
                """Runs on every way out. A no-op once a new rating was stored."""
                await db.jobs.update_one(
                    {
                        "_id": ObjectId(job["_id"]),
                        f"ratings.{user_id}.verdict": RATING_IN_PROGRESS,
                    },
                    (
                        {"$set": {f"ratings.{user_id}": old_rating}}
                        if old_rating
                        else {"$unset": {f"ratings.{user_id}": ""}}
                    ),
                )

            stack.push_async_callback(put_back)

            fresh_user = await _get_fresh_user(user_id)
            if not fresh_user:
                return 0

            hold = await hold_when_free(stack, fresh_user, "rating")
            if not hold.ok:
                print(f"[rating] Token cap hit mid-batch for {user_id}: {hold.message}")
                return 0

            allowed, quota_msg, _ = await check_and_increment_rating(
                fresh_user, jobs_to_rate=1
            )
            if not allowed:
                print(f"[rating] Rating quota exhausted for {user_id}: {quota_msg}")
                return 0
            # Embedding fast-path: skip LLM for clear non-matches
            sim: float | None = None
            from services.jd_text import is_incomplete_jd

            text = job.get("full_text") or job.get("snippet", "")
            thin = is_incomplete_jd(text) or is_cut_off(text)
            if cv_embedding and embeddings and not thin:
                jd_emb = await _get_jd_embedding(job, embeddings, user_id=user_id)
                if jd_emb:
                    sim = _cosine_similarity(cv_embedding, jd_emb)
                    if sim < EMBEDDING_SIMILARITY_CUTOFF:
                        rating = await _fast_low_score_rating(sim)
                        stamp_rating(rating, fresh_user)
                        log_rating_drift(job_id, old_rating, rating)
                        await db.jobs.update_one(
                            {"_id": ObjectId(job["_id"])},
                            {"$set": {f"ratings.{user_id}": rating}},
                        )
                        prefilter_count += 1
                        print(
                            f"[rating] [{job_id}] PRE-FILTER (cheap, no LLM) sim={sim:.3f} title='{job_title}' → score={rating.get('score')}"
                        )
                        return 1 if is_billable_rating(rating) else 0

            # Full accurate LLM rating, same prompt path as manual "Paste JD".
            # A cheap "fast" pass used to run first and only promoted to the
            # full prompt when its own (cruder) score was >= 7, so a real 8/9
            # match that the fast prompt under-scored as a 5 or 6 got stuck
            # there forever. That silently tanked match quality for crawled
            # jobs while manual paste-JD (always full prompt) stayed accurate.
            llm_count += 1
            sim_str = f" sim={sim:.3f}" if sim is not None else ""
            print(f"[rating] [{job_id}] LLM-FULL{sim_str} title='{job_title}'")
            try:
                rating = await rate_job_for_user(job, fresh_user)
                stamp_rating(rating, fresh_user)
                kept = keeps_old_rating(old_rating, rating)
                if not kept:
                    log_rating_drift(job_id, old_rating, rating)
                    await db.jobs.update_one(
                        {"_id": ObjectId(job["_id"])},
                        {"$set": {f"ratings.{user_id}": rating}},
                    )
                if kept or not is_billable_rating(rating):
                    hold.failed = True
                    await refund_rating(user_id, 1)
                    error_count += 1
                    print(f"[rating] [{job_id}] NOT-BILLABLE: {rating.get('verdict')}")
                else:
                    print(
                        f"[rating] [{job_id}] LLM-OK score={rating.get('score')} title='{job_title}'"
                    )
                return 1 if is_billable_rating(rating) else 0
            except Exception as e:
                hold.failed = True
                await refund_rating(user_id, 1)
                error_count += 1
                print(f"[rating] [{job_id}] UNEXPECTED ERROR during rating: {e}")
                await ai_events.log_event(
                    "ai_failure",
                    operation="rating",
                    user=user,
                    detail=ai_events.brief(e),
                    job_id=str(job_id),
                )
                return 0

    results = await asyncio.gather(
        *[rate_and_store(job) for job in jobs], return_exceptions=True
    )

    # Collect any top-level exceptions from gather
    for res in results:
        if isinstance(res, Exception):
            error_count += 1
            print(f"[rating] GATHER-EXCEPTION: {res}")

    rated_count = sum(1 for r in results if r == 1)

    print(f"[rating] === FINISHED {user_id} ===")
    print(
        f"[rating] [queue] Summary: total_in_queue={len(jobs)} | skipped(already_rated)={skipped_count} | prefiltered(cheap,no-LLM)={prefilter_count} | llm_full={llm_count} | errors={error_count} | successfully_stored={rated_count}"
    )
    return {
        "rated": rated_count,
        "skipped": skipped_count,
        "prefiltered": prefilter_count,
        "llm_calls": llm_count,
        "errors": error_count,
    }


# ── Roast mode ────────────────────────────────────────────────────────────────


@trace("roast_job_fit")
async def roast_job_fit(job: dict, user: dict) -> dict:
    cv = user.get("cv", {})
    structured = cv.get("structured", {})
    cv_text = f"""
Name: {structured.get("name")}
Summary: {structured.get("summary")}
Skills: {", ".join(flatten_skills(structured.get("skills", [])))}
Experience: {json.dumps(structured.get("experience", []))}
{_languages_and_certs(structured)}
""".strip()

    jd_context = fit_jd(job.get("full_text") or job.get("snippet"))

    user_id = str(user.get("_id", ""))
    try:
        llm = await env_llm(get_llm)
    except ModelUnavailableError as e:
        return {"roast": f"Roast failed: {e}", "savage_score": 0}
    provider = settings.llm_provider
    model = getattr(llm, "model", getattr(llm, "model_name", settings.openai_model))
    structured_llm = llm.with_structured_output(
        RoastResult,
        include_raw=True,
        method="function_calling",
        **structured_output_kwargs(provider),
    )

    messages = [
        SystemMessage(content=ROAST_SYSTEM_PROMPT),
        HumanMessage(
            content=f"{fence('JOB DESCRIPTION', jd_context)}\n\nCANDIDATE CV:\n{cv_text}"
        ),
    ]

    try:
        raw_result = await structured_llm.ainvoke(messages)
        if isinstance(raw_result, dict):
            result: RoastResult = raw_result.get("parsed")
            raw_msg = raw_result.get("raw")
            if user_id and raw_msg:
                await record_from_llm_response(
                    user_id,
                    raw_msg,
                    operation="roast",
                    provider=provider,
                    model=str(model or "unknown"),
                )
        else:
            result = raw_result
        return result.model_dump()
    except Exception as e:
        return {"roast": f"Roast failed: {str(e)[:150]}", "savage_score": 0}


# ── Job brief ─────────────────────────────────────────────────────────────────


@trace("generate_job_brief")
async def generate_job_brief(job: dict, user: dict, rating: dict) -> str:
    cv = user.get("cv", {})
    structured = cv.get("structured", {})

    experience_lines = []
    for exp in structured.get("experience", []):
        bullets = "\n".join(f"    - {b}" for b in exp.get("bullets", []))
        experience_lines.append(
            f"  {exp.get('title')} @ {exp.get('company')} "
            f"({exp.get('start')} - {exp.get('end')})\n{bullets}"
        )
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
        education_lines.append(
            f"  {edu.get('degree')}, {edu.get('institution')} "
            f"({edu.get('start')} - {edu.get('end')})"
            + (f", {edu['specialization']}" if edu.get("specialization") else "")
        )
    education_text = "\n".join(education_lines) or "  (none listed)"

    notes, never_claim = [], []
    for skill, note in (user.get("skill_overrides") or {}).items():
        had = shows_experience(str(note), skill)
        (notes if had else never_claim).append(f"  {skill}: {note}")

    about_me = user.get("about_me", "").strip()
    constraints_text = _build_constraints_block(user, job)

    from services.jd_text import is_incomplete_jd

    jd_body = fit_jd(job.get("full_text"))
    jd_warning = ""
    jd_label = "FULL JOB DESCRIPTION"
    if is_incomplete_jd(jd_body):
        jd_warning = (
            "⚠️  JD WARNING: The stored job description is incomplete (title/company only). "
            "Scores and gap analysis below may be unreliable until you paste the full JD "
            "via 'Paste JD' or open the URL and re-rate.\n\n"
        )

    if not jd_warning and (len(jd_body.strip()) < 800 or is_cut_off(jd_body)):
        jd_warning = (
            "⚠️  JD SNIPPET (partial): the stored description looks like a truncated preview. "
            "Fit score, structural mismatch, and location/work-authorization are UNVERIFIED "
            "until the full posting is checked.\n\n"
        )
        jd_label = "JD SNIPPET (partial, fetch full text before trusting fit score)"

    when = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    attribution = (
        f"Built by {settings.app_name.replace(' ', '')} ({settings.frontend_url.rstrip('/')}) "
        f"for {user.get('name') or 'you'} on {when}"
    )

    # Here, not at the top: apply_pack imports this module.
    from services import apply_pack as pack
    from services.cover_letter import LENGTH_RULE

    handoff_instructions = f"""
INSTRUCTIONS FOR YOUR AI ASSISTANT
==============================
Paste this ENTIRE document into ChatGPT / Claude / Grok.
{today_line(user)}
You are an expert CV writer and LaTeX author. Write a tailored CV and a cover letter for the job
below. MASTER CV means the CANDIDATE PROFILE below and JD means the job description below.
Never write "MASTER CV" in the CV or the letter.
{spelling_rule(job)}

FACTS, for the CV and the letter:
{pack.FACT_RULES}
- Never claim anything listed under GAPS or NEVER CLAIM, or any other skill the candidate lacks or
  only wants to learn. ABOUT ME and CONSTRAINTS say what the candidate wants: that is not experience.
- {pack.MISSING_TOOL_RULE}
- {pack.SKILL_LIMIT_RULE}
- SKILL NOTES are limits, not new facts: a note says how far the experience with that skill goes.
  Never say more than the note, and never turn it into a new job, project, duty or number.

1. A tailored CV, 2 pages at most:
- Experience: {pack.EXPERIENCE_RULE}
- Never drop a real experience line to reach a bullet count. If the CV runs over 2 pages, shorten
  the projects first.
{pack.TAILORING_RULE}
{pack.TENSE_RULE}
- Projects: {pack.PROJECT_COUNT_RULE}
{pack.PROJECT_TIER_RULE}
- Skills: put the ones this JD asks for first.
- Education: copy ALL entries in full, never leave one out.

2. A complete cover letter:
- {LENGTH_RULE}
- {pack.LETTER_GAP_RULE}
- Offer the candidate's work only to the COMPANY in the JOB BRIEF, never to a past employer or any
  other company.

3. A complete, compilable .tex file of that CV: start from LATEX BOILERPLATE below, keep its
   \\documentclass, packages, and section structure unchanged, fill in the placeholders.
==============================
""".strip()

    brief = f"""
{handoff_instructions}

JOB BRIEF
==============================
{attribution}
ROLE:       {job.get("title", "Unknown")}
COMPANY:    {job.get("company", "Unknown")}
URL:        {job.get("url", "N/A")}
FIT SCORE:  {rating.get("score") or "N/A"}/10
STRUCTURAL MISMATCH: {rating.get("structural_mismatch", False)}
{jd_warning}

MATCHED STRENGTHS:
{chr(10).join(f"  • {s}" for s in rating.get("matched_strengths", []))}

GAPS (for the candidate only: never claim one, never mention one in the CV or the letter):
{chr(10).join(f"  • {g}" for g in rating.get("gaps", []))}

VERDICT:
  {rating.get("verdict", "")}

ACTIONABLE TAILORING TIPS (use these when applying; the INSTRUCTIONS above and CONSTRAINTS below win on any conflict, e.g. never advise applying above/below the stated level, flag the disagreement instead):
{chr(10).join(f"  • {t}" for t in rating.get("tailoring_tips", [])) or "  (none generated)"}

==============================
CANDIDATE PROFILE
==============================
Name:     {structured.get("name", "")}
Summary:  {structured.get("summary", "")}
Skills:   {", ".join(flatten_skills(structured.get("skills", [])))}

ABOUT ME:
  {about_me or "(not set)"}

SKILL NOTES (limits, in the candidate's own words):
{chr(10).join(notes) or "  (none)"}

NEVER CLAIM (the candidate lacks these or only wants to learn them):
{chr(10).join(never_claim) or "  (none)"}

CONSTRAINTS:
{constraints_text}

EXPERIENCE:
{experience_text}

PROJECTS:
{projects_text}

EDUCATION:
{education_text}

{_languages_and_certs(structured)}

==============================
{jd_label}
==============================
{fence("JOB DESCRIPTION", jd_body) if jd_body.strip() else "(not available, listing had no description text stored)"}
==============================

{format_boilerplate_section(user, job)}
""".strip()

    return brief
