"""Deterministic checks around apply-pack LLM nodes (no LLM calls)."""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from services import keyword_coverage

EM_DASH = "\u2014"
EN_DASH = "\u2013"

_DATE_EN = re.compile(r"(\d|[A-Za-z]{3})" + EN_DASH + r"(\d|Present|[A-Z][a-z]{2})")
_NUM = re.compile(r"\d+(?:[.,]\d+)?%?")
_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9.+#/_-]*")

# Required CoverLetterParts fields. Absence fails integrity (never silent pass).
_REQUIRED_COVER_FIELDS = (
    "strongest_match",
    "concrete_example",
    "gaps_named",
    "close",
)

# Short ASCII codes for X-Apply-Pack-Warnings (frontend maps to copy).
PDF_WARN_CODES = frozenset(
    {
        "pdf_missing",
        "page_overflow",
        "pdftotext_failed",
        "empty_extract",
        "em_dash",
        "ligature",
        "replacement_chars",
        "bare_pipe",
        "type3_font",
        "reading_order",
        "contact_missing",
        "page2_mid_bullet",
        "no_widow_control",
        "unescaped_special",
    }
)
# A parser can not read these: the CV may be rejected, not just look odd.
PDF_HARD_CODES = frozenset(
    {
        "pdf_missing",
        "empty_extract",
        "replacement_chars",
        "type3_font",
        "reading_order",
        "contact_missing",
    }
)


def find_dashes(lines: list[str]) -> list[str]:
    hits = []
    for i, line in enumerate(lines, 1):
        if EM_DASH in line:
            hits.append(f"line {i}: em dash")
        for m in re.finditer(EN_DASH, line):
            ctx = line[max(0, m.start() - 3) : m.end() + 7]
            if not _DATE_EN.search(ctx):
                hits.append(f"line {i}: en dash outside a date range")
    return hits


def find_bare_pipes(latex: str) -> list[str]:
    """Return short codes (one per hit max) for bare | outside \\textbar."""
    for line in latex.splitlines():
        if "|" in line.replace("\\textbar", ""):
            return ["bare_pipe"]
    return []


# Same thing written two ways: not a new term when the other form is already there.
_ALIAS_GROUPS = [
    {"ui", "interface", "interfaces"},
    {"ci", "ci/cd", "cicd"},
    {"api", "apis"},
    {"js", "javascript"},
    {"ts", "typescript"},
    {"postgres", "postgresql"},
    {"k8s", "kubernetes"},
]
_ALIASES: dict[str, set[str]] = {}
for _g in _ALIAS_GROUPS:
    for _w in _g:
        _ALIASES.setdefault(_w, set()).update(_g - {_w})


# Generic words (not tools) whose other form may come from the posting itself.
GENERIC_ALIAS_WORDS = {"ui", "interface", "interfaces", "api", "apis"}


def vocab_of(text: str) -> set[str]:
    """Lower-cased words of `text`; a slash-joined word also gives its parts
    (delivery/testing -> delivery, testing)."""
    out: set[str] = set()
    for w in _TOKEN.findall(text or ""):
        w = w.lower().strip(".,;:")
        out.add(w)
        out.update(p for p in w.split("/") if p)
    return out


def _known(term: str, vocab: set[str]) -> bool:
    return (
        term in vocab
        or bool(_ALIASES.get(term, set()) & vocab)
        or keyword_coverage.concept_implied(
            term, vocab
        )  # CI from GitHub Actions, SQL from MySQL
    )


def _facts(text: str) -> tuple[set[str], set[str]]:
    nums = set(_NUM.findall(text))
    techs: set[str] = set()
    for sentence in re.split(r"(?<=[.!?:])\s+|\n", text):
        words = _TOKEN.findall(sentence)
        # A hyphenated compound is its parts ("React-based" is React plus a plain
        # word), so a known term inside it is not a new one.
        parts = [p for w in words[1:] for p in re.split(r"[-/]", w.rstrip(".")) if p]
        for w in parts:
            # _TOKEN keeps a sentence-ending "." ("teams."): drop it first, or
            # every last word of a sentence counts as technical. Inner dots
            # ("Node.js", "ASP.NET") still do.
            w = w.rstrip(".")
            if not w or w in (
                "I",
                "A",
                "CV",
                "JD",
                "ATS",
            ):  # pronoun / article / document words, not tools
                continue
            technical = any(c.isupper() for c in w[1:]) or any(
                c in w for c in "0123456789.+#/_"
            )
            if technical or w[0].isupper():
                techs.add(w.lower().strip(".,;:"))
    return nums, techs


def new_facts(
    before: str,
    after: str,
    *,
    pack_vocab: set[str] | None = None,
    pack_nums: set[str] | None = None,
) -> list[str]:
    """new number/term in `after` vs `before`, allowlisted against a wider vocab.

    `pack_vocab`/`pack_nums`, when given, cover the whole pack (summary +
    experience + cover) so a term/number that just moved sections (e.g. a
    bullet's tool name echoed into the summary) is not flagged as invented -
    only the section-local `before` is used otherwise.
    """
    n0, t0 = _facts(before)
    n1, t1 = _facts(after)
    vocab = pack_vocab if pack_vocab is not None else vocab_of(before)
    nums_allowed = pack_nums if pack_nums is not None else n0
    new_nums = sorted(n for n in (n1 - n0) if n not in nums_allowed)
    new_terms = sorted(t for t in t1 - t0 if not _known(t, vocab))
    return [f"new number: {n}" for n in new_nums] + [
        f"new term: {t}" for t in new_terms
    ]


def _flatten_experience(exp: list) -> tuple[str, dict[str, int], dict[str, set[str]]]:
    """Return joined text, bullet counts by company, numbers by company."""
    chunks: list[str] = []
    counts: dict[str, int] = {}
    nums: dict[str, set[str]] = {}
    for role in exp or []:
        if isinstance(role, dict):
            company = (role.get("company") or "role").strip() or "role"
            bullets = role.get("bullets") or []
            texts = []
            for b in bullets:
                if isinstance(b, dict):
                    texts.append(b.get("text") or "")
                else:
                    texts.append(getattr(b, "text", None) or str(b))
        else:
            company = (getattr(role, "company", None) or "role").strip() or "role"
            bullets = getattr(role, "bullets", None) or []
            texts = [getattr(b, "text", None) or str(b) for b in bullets]
        counts[company] = len(texts)
        joined = "\n".join(texts)
        nums[company] = set(_NUM.findall(joined))
        chunks.append(f"{company}\n{joined}")
    return "\n\n".join(chunks), counts, nums


def _cover_field(cover: Any, key: str):
    if cover is None:
        return None
    if isinstance(cover, dict):
        return cover.get(key)
    return getattr(cover, key, None)


def cover_missing_fields(cover: Any) -> list[str]:
    """Loud failures when required cover fields are absent or empty.

    `gaps_named` is a list where `[]` is a legitimate "no gaps" answer, not a
    missing field - only its absence (None) counts as missing here. A real
    drop (candidate had gaps, humanizer erased them) is caught separately in
    `humanizer_integrity_failures` by comparing before/after.
    """
    if cover is None:
        return ["cover missing entirely"]
    missing: list[str] = []
    for key in _REQUIRED_COVER_FIELDS:
        val = _cover_field(cover, key)
        if key == "gaps_named":
            if val is None:
                missing.append(f"cover missing field: {key}")
        elif val is None or val == "":
            missing.append(f"cover missing field: {key}")
    return missing


def _cover_text(cover: Any) -> str:
    if not cover:
        return ""
    parts: list[str] = []
    for k in (*_REQUIRED_COVER_FIELDS, "why_this_job"):
        v = _cover_field(cover, k)
        if isinstance(v, list):
            parts.extend(str(x) for x in v)
        elif v:
            parts.append(str(v))
    return "\n".join(parts)


def _roles_by_company(exp: list) -> dict[str, list[str]]:
    """company -> bullet texts (same company-name rule as _flatten_experience)."""
    out: dict[str, list[str]] = {}
    for role in exp or []:
        get = (
            role.get
            if isinstance(role, dict)
            else (lambda k, d=None, r=role: getattr(r, k, d))
        )
        company = (get("company") or "role").strip() or "role"
        out[company] = [
            (
                (b.get("text") or "")
                if isinstance(b, dict)
                else (getattr(b, "text", None) or str(b))
            )
            for b in (get("bullets") or [])
        ]
    return out


def _projects_by_name(projects: list) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for p in projects or []:
        get = (
            p.get if isinstance(p, dict) else (lambda k, d=None, r=p: getattr(r, k, d))
        )
        out[(get("name") or "project").strip() or "project"] = [
            str(b) for b in (get("bullets") or [])
        ]
    return out


def _has_term(term: str, text: str) -> bool:
    """Exact keep-term check: case-insensitive, whole word, hyphens as written."""
    return bool(re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", text or "", re.I))


def humanizer_field_failures(
    before: dict, after: dict, keep_terms: list[str] | None = None
) -> dict[str, list[str]]:
    """Integrity failures per field: "summary", "cover", "exp:<company>".

    A field with no entry passed. Terms/numbers are allowlisted against the whole
    pack's before-text, so a term that just moved between fields is not invented.
    `keep_terms` that sit in a field's before-text must still be in its after-text.
    """
    out: dict[str, list[str]] = {}

    def add(key: str, items: list[str]) -> None:
        if items:
            out.setdefault(key, []).extend(items)

    b_cov, a_cov = before.get("cover_letter"), after.get("cover_letter")
    add("cover", cover_missing_fields(b_cov))
    add("cover", [f"after {m}" for m in cover_missing_fields(a_cov)])
    if _cover_field(b_cov, "gaps_named") and not _cover_field(a_cov, "gaps_named"):
        add("cover", ["after cover dropped all gaps_named"])

    b_sum = before.get("tailored_summary") or ""
    a_sum = after.get("tailored_summary") or ""
    if not b_sum:
        add("summary", ["before missing field: tailored_summary"])
    if not a_sum:
        add("summary", ["after missing field: tailored_summary"])

    b_roles = _roles_by_company(before.get("tailored_experience") or [])
    a_roles = _roles_by_company(after.get("tailored_experience") or [])
    b_text, _, _ = _flatten_experience(before.get("tailored_experience") or [])
    b_c = _cover_text(b_cov)
    a_c = _cover_text(a_cov)
    b_projs = _projects_by_name(before.get("selected_projects") or [])
    a_projs = _projects_by_name(after.get("selected_projects") or [])
    b_proj_text = "\n".join("\n".join(v) for v in b_projs.values())
    pack_before = f"{b_sum}\n{b_text}\n{b_proj_text}\n{b_c}"
    pack_vocab = vocab_of(pack_before)
    pack_nums = set(_NUM.findall(pack_before))

    add(
        "summary",
        [
            f"summary {f}"
            for f in new_facts(b_sum, a_sum, pack_vocab=pack_vocab, pack_nums=pack_nums)
        ],
    )
    add("summary", find_dashes(a_sum.splitlines()))

    for company, bullets in b_roles.items():
        key = f"exp:{company}"
        if company not in a_roles:
            add(key, [f"{company}: missing after humanizing"])
            continue
        got = a_roles[company]
        if len(got) != len(bullets):
            add(key, [f"{company}: bullet count {len(got)} != {len(bullets)}"])
        bt, at = "\n".join(bullets), "\n".join(got)
        add(
            key,
            [
                f"experience {f}"
                for f in new_facts(bt, at, pack_vocab=pack_vocab, pack_nums=pack_nums)
            ],
        )
        add(key, find_dashes(at.splitlines()))
    for name, bullets in b_projs.items():
        key = f"proj:{name}"
        if name not in a_projs:
            add(key, [f"{name}: missing after humanizing"])
            continue
        got = a_projs[name]
        if len(got) != len(bullets):
            add(key, [f"{name}: bullet count {len(got)} != {len(bullets)}"])
        bt, at = "\n".join(bullets), "\n".join(got)
        add(
            key,
            [
                f"project {f}"
                for f in new_facts(bt, at, pack_vocab=pack_vocab, pack_nums=pack_nums)
            ],
        )
        add(key, find_dashes(at.splitlines()))
    if not b_roles:
        add("exp:*", ["before missing field: tailored_experience"])
    if not a_roles:
        add("exp:*", ["after missing field: tailored_experience"])

    # Tools the letter names in a gap sentence ("I have not used SQL or CI/CD")
    # are honest admissions, not new claims. Only terms that appear nowhere but
    # a gap sentence are exempt; numbers there are still checked.
    gap_text = "\n".join(str(g) for g in (_cover_field(a_cov, "gaps_named") or []))
    main_text = a_c.replace(gap_text, "") if gap_text else a_c
    gap_only = _facts(gap_text)[1] - _facts(main_text)[1]
    add(
        "cover",
        [
            f"cover {f}"
            for f in new_facts(b_c, a_c, pack_vocab=pack_vocab, pack_nums=pack_nums)
            if not (f.startswith("new term: ") and f[len("new term: ") :] in gap_only)
        ],
    )
    add("cover", find_dashes(a_c.splitlines()))

    # Summary, experience and project bullets only: the letter uses a JD term only when it fits.
    for term in keep_terms or []:
        if _has_term(term, b_sum) and not _has_term(term, a_sum):
            add("summary", [f"lost keep term: {term}"])
        for company, bullets in b_roles.items():
            if (
                company in a_roles
                and _has_term(term, "\n".join(bullets))
                and not _has_term(term, "\n".join(a_roles[company]))
            ):
                add(f"exp:{company}", [f"lost keep term: {term}"])
        for name, bullets in b_projs.items():
            if (
                name in a_projs
                and _has_term(term, "\n".join(bullets))
                and not _has_term(term, "\n".join(a_projs[name]))
            ):
                add(f"proj:{name}", [f"lost keep term: {term}"])
    return out


def humanizer_integrity_failures(before: dict, after: dict) -> list[str]:
    """Flat list of every field failure (empty = the whole pass is clean)."""
    return [
        f for fails in humanizer_field_failures(before, after).values() for f in fails
    ]


_NOTE_OK_WORDS = {
    "cv",
    "jd",
    "ats",
    "essential",
    "preferred",
    "desirable",
    "master",
    "jobradar",
    "r1",
    "r2",
    "r3",
    "linkedin",
    "github",
}


def validate_notes(notes: list[str], source_text: str) -> tuple[list[str], list[str]]:
    """Keep a note only if every number and technical term in it is in `source_text`
    (master CV + JD + title/company). Returns (kept, dropped). "Needs your input"
    questions come from the ATS issue list and are passed through."""
    vocab = {
        w.lower().strip(".,;:") for w in _TOKEN.findall(source_text)
    } | _NOTE_OK_WORDS
    nums = set(_NUM.findall(source_text))
    kept, dropped = [], []
    for note in notes or []:
        n_nums, n_terms = _facts(note)
        bad = [n for n in n_nums if n not in nums] + [
            t for t in n_terms if t not in vocab
        ]
        if bad and not note.startswith("Needs your input:"):
            dropped.append(note)
        else:
            kept.append(note)
    return kept, dropped


_ISSUE_PREFIX = re.compile(
    r"^\s*\[?\s*(R[123])\s*[|/]\s*(drafter|humanizer|user)\s*\]?\s*[:\-]?\s*",
    re.I,
)
_ISSUE_PREFIX_TIER_ONLY = re.compile(
    r"^\s*\[?\s*(R[123])\s*\]?\s*[:\-]?\s*",
    re.I,
)


_UNSUPPORTED = re.compile(
    r"unsupported|not (?:supported|in|found in|backed)|unbacked|invented|fabricat|no source|not in (?:the )?master",
    re.I,
)


def _unsupported_to_drafter(tier: str, owner: str, text: str) -> tuple[str, str]:
    """An unsupported claim is a screen-out (R2) fixed by the drafter (revise)."""
    if owner in ("humanizer", "drafter") and _UNSUPPORTED.search(text or ""):
        return ("R2" if tier == "R3" else tier), "drafter"
    return tier, owner


def _normalize_issue(issue: Any) -> tuple[str, str, str, bool]:
    """
    Return (tier, owner, text, parsed_ok).
    Structured dict/model preferred. Legacy strings need a clear [R#|owner] prefix;
    unparseable strings are not guessed into revise; caller routes to user_questions.
    """
    if issue is None:
        return "R2", "user", "", False
    if hasattr(issue, "model_dump"):
        issue = issue.model_dump()
    if isinstance(issue, dict) and (
        "tier" in issue or "owner" in issue or "reason" in issue or "text" in issue
    ):
        tier = str(issue.get("tier") or "").strip().upper()
        owner = str(issue.get("owner") or "").strip().lower()
        text = (
            str(issue.get("reason") or issue.get("text") or "").strip()
            or str(issue.get("direction") or "").strip()
        )
        if tier not in ("R1", "R2", "R3") or owner not in (
            "drafter",
            "humanizer",
            "user",
        ):
            return tier or "R2", "user", text or str(issue), False
        if tier == "R3" and owner == "drafter":
            owner = "humanizer"
        return (*_unsupported_to_drafter(tier, owner, text), text, True)

    raw = str(issue).strip()
    if not raw:
        return "R2", "user", "", False
    m = _ISSUE_PREFIX.match(raw)
    if m:
        tier = m.group(1).upper()
        owner = m.group(2).lower()
        text = raw[m.end() :].strip()
        if tier == "R3" and owner == "drafter":
            owner = "humanizer"
        return (*_unsupported_to_drafter(tier, owner, text), text, True)
    # Tier-only prefix without owner: do not invent an owner, escalate to user.
    m2 = _ISSUE_PREFIX_TIER_ONLY.match(raw)
    if m2:
        tier = m2.group(1).upper()
        text = raw[m2.end() :].strip()
        return tier, "user", text or raw, False
    return "R2", "user", raw, False


def classify_ats_issue(issue: Any) -> tuple[str, str, str]:
    """Return (tier, owner, text). Unparseable → owner user (safe bucket)."""
    tier, owner, text, _ok = _normalize_issue(issue)
    return tier, owner, text


def split_ats_issues(issues: list) -> tuple[list[str], list[str], list[str]]:
    """Split into (revise_issues, humanizer_brief, user_questions).

    Structured issues route by tier/owner. Unparseable legacy strings go to
    user_questions (never silently into revise).
    """
    revise: list[str] = []
    humanizer: list[str] = []
    user_q: list[str] = []
    for issue in issues or []:
        tier, owner, text, parsed_ok = _normalize_issue(issue)
        if not text:
            continue
        if not parsed_ok or owner == "user":
            label = text if parsed_ok else f"Unparsed ATS issue (needs review): {text}"
            user_q.append(label)
        elif tier == "R3" or owner == "humanizer":
            humanizer.append(text)
        else:
            revise.append(f"[{tier}] {text}")
    return revise, humanizer, user_q


_REF_STRIP = re.compile(r"\\(?:href|url)\{[^}]*\}")


def find_source_issues(latex: str) -> list[str]:
    """LaTeX source checks: widow/club control in the preamble, and unescaped & # _ (and a
    % in mid-line, which comments the rest of the line out) in the body text."""
    codes: list[str] = []
    head, _, body = latex.partition("\\begin{document}")
    if not (
        re.search(r"\\clubpenalty\s*=\s*10000", head)
        and re.search(r"\\widowpenalty\s*=\s*10000", head)
    ):
        codes.append("no_widow_control")
    for line in body.splitlines():
        text = _REF_STRIP.sub("", line)
        text = re.sub(r"\\[\\&%#_{}$]", "", text)  # escaped characters and line breaks
        text = re.sub(r"\\(?:href|url|texttt)\{[^}]*\}", "", text)
        if re.match(r"\s*%", text):  # a whole-line comment
            continue
        if re.search(r"[&#_]", text) or re.search(r"\S\s*%", text):
            codes.append("unescaped_special")
            break
    return codes


def check_pdf_bytes(
    pdf: bytes, *, page_count: int | None = None, expect: dict | None = None
) -> list[str]:
    """Return short warning codes (ASCII). Frontend maps to user-facing text.

    `expect` (optional): {"contact": [strings that must be plain text], "headings": [section
    titles in the order they should read]}.
    """
    if not pdf:
        return ["pdf_missing"]
    codes: list[str] = []
    if page_count is not None and page_count > 1:
        codes.append("page_overflow")
    if not shutil.which("pdftotext"):
        return codes
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "cv.pdf"
        path.write_bytes(pdf)

        def run(*args: str) -> str:
            out = subprocess.run(
                [*args, str(path), "-"],
                check=False,
                capture_output=True,
                text=True,
                timeout=20,
            )
            return out.stdout or ""

        try:
            text = run("pdftotext", "-layout")
        except Exception:
            return codes + ["pdftotext_failed"]
        if len(text.strip()) < 40:
            codes.append("empty_extract")
        if EM_DASH in text:
            codes.append("em_dash")
        if "ﬁ" in text or "ﬂ" in text or "ﬀ" in text:
            codes.append("ligature")
        if text.count("\ufffd") > 2:
            codes.append("replacement_chars")

        # fonts: a Type 3 font is a bitmap-like glyph set that parsers read badly
        if shutil.which("pdffonts"):
            try:
                fonts = subprocess.run(
                    ["pdffonts", str(path)],
                    check=False,
                    capture_output=True,
                    text=True,
                    timeout=20,
                ).stdout
                if re.search(r"\bType 3\b", fonts):
                    codes.append("type3_font")
            except Exception:
                pass

        # reading order: extraction without -layout follows the content stream, which is
        # what a parser reads. Contact details must be plain text, headings in order.
        if expect:
            try:
                raw = run("pdftotext")
            except Exception:
                raw = ""
            flat = re.sub(r"\s+", " ", raw)
            if any(
                c and re.sub(r"\s+", " ", c) not in flat
                for c in expect.get("contact", [])
            ):
                codes.append("contact_missing")
            pos = [flat.find(h) for h in expect.get("headings", [])]
            found = [p for p in pos if p >= 0]
            if found != sorted(found):
                codes.append("reading_order")

        # page 2 must not open in the middle of a bullet (lower-case first word)
        if page_count is not None and page_count > 1:
            try:
                first = next(
                    (
                        l.strip()
                        for l in run("pdftotext", "-f", "2", "-l", "2").splitlines()
                        if l.strip()
                    ),
                    "",
                )
            except Exception:
                first = ""
            if first and first[0].islower():
                codes.append("page2_mid_bullet")
    return codes
