"""Measured keyword coverage for the CV and the cover letter.

The ATS pass lists the job's key terms (a model, once). Everything here is plain
code on top of that list: does each term really appear in the final CV text and
in the letter, and does your master CV have it when the text left it out? No
model call, so the numbers are reproducible and cannot be talked up.
"""

from __future__ import annotations

import re

_TOKEN = re.compile(r"[a-z0-9]+[+#]*")
_WORDS = re.compile(r"[A-Za-z0-9]+[+#]*")  # the same, with the case kept
_PAREN = re.compile(r"\s*\([^)]*\)")
MAX_TERM_LEN = 40
MAX_TERM_WORDS = 3  # short skill terms only; whole sentences are not keywords
_PREFIX = re.compile(r"^\s*\[[^\]]*\]\s*")  # "[Essential] ", "[Preferred] "
_SUFFIX = re.compile(r"\s+(?:in production|experience|skills?)$", re.I)
_MAX_WINDOW = 6

# Short forms people write in CVs. Applied to single tokens on both sides.
_ALIASES = {
    "k8s": "kubernetes",
    "postgres": "postgresql",
    "js": "javascript",
    "ts": "typescript",
    "gcp": "googlecloud",
    "ml": "machinelearning",
    "golang": "go",
    "mongo": "mongodb",
    "tf": "terraform",
    "webapp": "webapplication",
    "react": "reactjs",  # but not in "React Native", see _is_react_native
}


# Work-mode and job-detail words are never keywords, nor are place names.
_NOT_KEYWORDS = {
    "hybrid",
    "remote",
    "onsite",
    "on-site",
    "on site",
    "full-time",
    "full time",
    "part-time",
    "part time",
    "permanent",
    "contract",
    "temporary",
    "freelance",
    "internship",
    # countries and regions
    "ireland",
    "uk",
    "united kingdom",
    "england",
    "scotland",
    "wales",
    "usa",
    "united states",
    "canada",
    "germany",
    "france",
    "spain",
    "italy",
    "netherlands",
    "belgium",
    "sweden",
    "norway",
    "denmark",
    "finland",
    "poland",
    "portugal",
    "switzerland",
    "austria",
    "india",
    "australia",
    "new zealand",
    "singapore",
    "japan",
    "china",
    "brazil",
    "mexico",
    "eu",
    "europe",
    "emea",
    "apac",
    "dach",
    # cities
    "dublin",
    "cork",
    "galway",
    "limerick",
    "waterford",
    "belfast",
    "london",
    "manchester",
    "edinburgh",
    "glasgow",
    "bristol",
    "birmingham",
    "leeds",
    "cambridge",
    "oxford",
    "berlin",
    "munich",
    "hamburg",
    "frankfurt",
    "paris",
    "madrid",
    "barcelona",
    "lisbon",
    "amsterdam",
    "rotterdam",
    "utrecht",
    "brussels",
    "stockholm",
    "copenhagen",
    "oslo",
    "helsinki",
    "warsaw",
    "zurich",
    "vienna",
    "milan",
    "rome",
    "toronto",
    "vancouver",
    "montreal",
    "new york",
    "san francisco",
    "seattle",
    "austin",
    "boston",
    "chicago",
    "los angeles",
    "sydney",
    "melbourne",
    "brisbane",
    "singapore",
    "bangalore",
    "mumbai",
    "pune",
}


def _strip(token: str) -> str:
    # APIs / API, pipelines / pipeline. Keep short words and "...ss" as they are.
    if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        token = token[:-1]
    return token


# Alias table in the same normalised form the tokens use.
_ALIAS = {_strip(k): _strip(v) for k, v in _ALIASES.items()}

# A concept word is implied by a named tool: GitHub Actions shows CI/CD, FastAPI or Express
# shows REST, MySQL or PostgreSQL shows SQL. One table, used by coverage, skill stripping
# and the new-term check. A tool that is not in the CV (Kubernetes, Terraform) is never implied.
_CONCEPT_TOOLS = {
    "cicd": [
        "github actions",
        "gitlab ci",
        "jenkins",
        "circleci",
        "travis ci",
        "continuous integration",
        "azure devops",
        "bitbucket pipelines",
        "argo cd",
    ],
    "rest": [
        "express",
        "fastapi",
        "flask",
        "django",
        "spring boot",
        "nestjs",
        "fastify",
        "koa",
        "rails",
        "laravel",
        "asp.net",
        "rest api",
    ],
    "sql": [
        "mysql",
        "postgresql",
        "postgres",
        "sqlite",
        "mariadb",
        "sql server",
        "mssql",
        "oracle",
        "snowflake",
        "bigquery",
        "redshift",
    ],
    "container": ["docker", "podman", "kubernetes", "containerd"],
    "websocket": ["socket.io"],
    "versioncontrol": ["git", "github", "gitlab", "bitbucket"],
    "nosql": ["mongodb", "dynamodb", "cassandra", "couchdb", "firestore"],
}
_CONCEPT_KEYS = {
    "cicd": "cicd",
    "ci": "cicd",
    "cd": "cicd",
    "continuousintegration": "cicd",
    "rest": "rest",
    "api": "rest",
    "restapi": "rest",
    "restful": "rest",
    "restfulapi": "rest",
    "restapidesign": "rest",
    "sql": "sql",
    "webservice": "rest",
    "restfulwebservice": "rest",
    "container": "container",
    "containerization": "container",
    "containerisation": "container",
    "websocket": "websocket",
    "versioncontrol": "versioncontrol",
    "nosql": "nosql",
}
_SYN = {
    _strip(k): [
        _strip("".join(re.findall(r"[a-z0-9]+", t.lower()))) for t in _CONCEPT_TOOLS[g]
    ]
    for k, g in _CONCEPT_KEYS.items()
}


def concept_implied(word: str, words: set[str]) -> bool:
    """Is this concept word (ci, ci/cd, rest, sql) implied by a named tool among `words`
    (lower-case words of the CV text)?"""
    group = _CONCEPT_KEYS.get(_strip(re.sub(r"[^a-z0-9]", "", (word or "").lower())))
    if not group:
        return False
    return any(
        all(w in words for w in re.findall(r"[a-z0-9.+#]+", tool))
        for tool in _CONCEPT_TOOLS[group]
    )


def _in_pool(key: str, pool: set[str]) -> bool:
    return key in pool or any(alt in pool for alt in _SYN.get(key, ()))


def _canon(token: str) -> str:
    return token  # plurals are folded on the joined key, see _key


def _tokens(text: str) -> list[str]:
    return [_canon(t) for t in _TOKEN.findall((text or "").lower())]


# Short names that are also ordinary words: (before, after) that make it the ordinary word.
# Anything else in its usual spelling counts, so a real skill is not lost.
_ORDINARY = {
    "go": (
        r"\bno[-\s]$",
        r"[-\s]*(?:to[-\s]+market|live|ahead|no[-\s]?go|beyond|above|through|further|forward)\b",
    ),
    "r": (r"(?!)", r"\s*&\s*[DBR]\b"),
    "c": (
        r"(?:\bobjective-|\b(?:vitamin|series|grade|plan|class|category|level|band)\s)$",
        r"[-\s]*(?:level|suite|section)\b|/o\b",
    ),
    "rest": (r"(?!)", r"\s+of\b"),
    "net": (r"(?!)", r"\s+(?:revenue|profit|income|worth|sales|promoter)\b"),
    "ml": (r"(?!)", r"(?!)"),
}


def _is_ordinary_word(text: str, start: int, end: int) -> bool:
    """ "go" in "go to market", "rest" in "the rest of the team", "ml" in "5 ml"."""
    word = text[start:end]
    low = word.lower()
    if low not in _ORDINARY:
        return False
    if low == "go" and word != "go":
        return False  # a capital Go is the language: "Used Go to build APIs"
    before, after = text[max(0, start - 30) : start], text[end : end + 30]
    left, right = _ORDINARY[low]
    if re.search(left, before, re.I) or re.match(right, after, re.I):
        return True
    if low == "net":  # ".NET" and "ASP.NET", not "example.net"
        dotted = re.search(r"(?:(?<!\w)|\b(?:asp|vb|ado))\.$", before, re.I)
        return not (
            dotted or word == "NET" or re.match(r"\s+(?:core|framework)\b", after, re.I)
        )
    if low == "ml":
        return word == "ml" and bool(re.search(r"\d\s*$", before))
    # "go to meetings", but "moved from go to rust". Any other use counts as the skill: a
    # real one that is missed costs the user more than an ordinary word that is counted.
    return (
        low == "go"
        and bool(re.match(r"\s+to\b", after))
        and not re.search(r"\b(?:in|with|using|from)\s+$", before, re.I)
    )


def _words_of(text: str) -> tuple[list[str], set[int]]:
    """The tokens of a text, and the places of those that are only an ordinary word there.
    They still count as part of a longer name ("go to market")."""
    text = text or ""
    found = list(_WORDS.finditer(text))
    return [m.group(0).lower() for m in found], {
        i for i, m in enumerate(found) if _is_ordinary_word(text, m.start(), m.end())
    }


def _named_in(text: str, longest: int) -> set[str]:
    """Every name `text` has, in the form _joined gives a term."""
    return _compacts(*_words_of(text), longest=longest)


def _is_react_native(tokens: list[str], i: int) -> bool:
    return tokens[i] == "react" and tokens[i + 1 : i + 2] == ["native"]


def _compacts(tokens: list[str], ordinary=frozenset(), *, longest: int) -> set[str]:
    """Every run of 1..longest neighbouring tokens, joined: 'node js' -> 'nodejs'."""
    out = set()
    for i in range(len(tokens)):
        joined = ""
        for n in range(min(longest, len(tokens) - i)):
            joined += tokens[i + n]
            if n == 0 and (i in ordinary or _is_react_native(tokens, i)):
                continue  # an ordinary word; or another framework, not React
            key = _strip(joined)
            out.add(key)
            if key in _ALIAS:
                out.add(_ALIAS[key])
    return out


def _joined(tokens: list[str]) -> str:
    key = _strip("".join(tokens))
    return _ALIAS.get(key, key)


def term_in_text(term: str, text: str) -> bool:
    t = _tokens(term)
    if not t:
        return False
    return _in_pool(_joined(t), _named_in(text, max(len(t) + 1, _MAX_WINDOW)))


# "MongoDB or PostgreSQL", "React/Vue": alternatives, split into separate keywords. A candidate
# who has one of them meets the requirement, see coverage(groups=...). Fixed names that
# merely contain a slash are never split.
_ALT_SPLIT = re.compile(r"\s+(?:and/or|or)\s+|\s*/\s*|\s*\|\s*", re.I)
_WHOLE_TERMS = {
    "ci/cd",
    "a/b",
    "a/b testing",
    "tcp/ip",
    "i/o",
    "pl/sql",
    "ui/ux",
    "ux/ui",
}


def _clean_term(item) -> str:
    return (
        _SUFFIX.sub("", _PAREN.sub("", _PREFIX.sub("", str(item or ""))))
        .strip()
        .rstrip(".,;:")
        .strip()
    )


def _alternatives(term: str) -> list[str]:
    """['MongoDB', 'PostgreSQL'] for 'MongoDB or PostgreSQL'; [] when it is one keyword."""
    # A long phrase is dropped as a whole later; splitting it would leak its pieces as keywords.
    if (
        term.lower() in _WHOLE_TERMS
        or len(term) > MAX_TERM_LEN
        or len(term.split()) > MAX_TERM_WORDS
    ):
        return []
    parts = [_clean_term(p) for p in _ALT_SPLIT.split(term)]
    parts = [p for p in parts if len(p) >= 2]
    return (
        parts if len(parts) >= 2 and len(parts) == len(_ALT_SPLIT.split(term)) else []
    )


def normalize_terms(raw: list[str]) -> list[str]:
    seen, out = set(), []
    for item in raw or []:
        whole = _clean_term(item)
        for term in _alternatives(whole) or [whole]:
            if (
                not term
                or len(term) > MAX_TERM_LEN
                or len(term.split()) > MAX_TERM_WORDS
            ):
                continue
            if term.lower() in seen or term.lower() in _NOT_KEYWORDS:
                continue
            seen.add(term.lower())
            out.append(term)
    return out


def alt_groups(raw: list[str]) -> list[list[str]]:
    """The alternative sets found in a raw keyword list, e.g. [['MongoDB', 'PostgreSQL']].
    Pass the result to coverage(groups=...) so one of them is enough."""
    out = []
    for item in raw or []:
        alts = _alternatives(_clean_term(item))
        if alts and alts not in out:
            out.append(alts)
    return out


def only_in_jd(terms: list[str], jd_text: str) -> list[str]:
    """Clean the list, then keep only terms the JD text itself contains (case-insensitive,
    whole word). Terms the model took from the CV, not the JD, are dropped."""
    return [
        t
        for t in normalize_terms(terms)
        if re.search(r"(?<!\w)" + re.escape(t) + r"(?!\w)", jd_text or "", re.I)
    ]


def skill_in_text(item: str, text: str) -> bool:
    """Is this skill named in `text`, directly or by a known alias (postgres = PostgreSQL)?
    A concept word counts when a tool in `text` implies it (CI/CD from GitHub Actions);
    a named tool the text lacks never does.
    The whole item must match, so notes written into a skill ("Power BI (evidenced via ...)")
    do not pass; see clean_skill for the bare name."""
    t = _tokens(item)
    if not t:
        return False
    return _in_pool(_joined(t), _named_in(text, max(len(t) + 1, _MAX_WINDOW)))


def clean_skill(item: str, text: str) -> str | None:
    """The item as it may ship: unchanged if `text` names it, the bare name if only
    a trailing "(note)" made it fail, else None. A limit the CV puts on the skill, such as
    "(familiar)", always ships with it."""
    base = _PAREN.sub("", item or "").strip()
    whole = skill_in_text(item, text)
    if not whole and not (base and skill_in_text(base, text)):
        return None
    limit = skill_limit(base, text)
    if limit and limit.lower() not in item.lower():
        return f"{base} ({limit})"
    return item if whole else base


# Notes that say "less than full experience".
_LIMIT = re.compile(
    r"\b(?:familiar(?:ity)?|basics?(?!\s+auth)|beginner|novice|elementary|introductory|"
    r"fundamentals|exposure|coursework|tutorials?|theory|theoretical|limited|"
    r"some experience|not (?:yet )?(?:deployed|used)|(?:currently|still) learning)\b|"
    r"^learning$",
    re.I,
)
# Plain ways to say "I do not have this skill".
_NOT_HAD = (
    r"(?:i |i've |i have )?(?:never|haven't|have not|have never)(?: (?:really|actually|ever))?"
    r" (?:used|tried|touched|learned|learnt|worked with){it}?",
    r"(?:i |i've )?(?:have |had |got )?(?:no|zero|absolutely no)(?: prior| previous)?"
    r" (?:experience|knowledge)(?: (?:with|of|in|using))?{it}?",
    r"(?:i )?(?:(?:don't|do not) have|(?:haven't|have not)(?: got)?)(?: any)?"
    r" (?:experience|knowledge)(?: (?:with|of|in|using))?{it}?",
    r"(?:i )?(?:don't|do not) (?:have|know){it}?",
    r"none|no|never|not yet|n/a",
)
_WISH = (
    r"(?:i |i'm |i am |i'd |i would )?(?:really )?(?:want|would like|would love|like|love|hope"
    r"|hoping|plan|planning|keen|wish) to learn{it}?(?: (?:next|soon|one day|some day))*"
)


def shows_experience(note: str, skill: str = "") -> bool:
    """False only when the whole skill note is a plain denial, or nothing but a wish to learn
    the skill. With anything else in it, the skill stays: a true skill left off the CV is
    worse than a weak one on it."""
    it = (
        rf"(?: (?:it|this|that|them|any|any of it|{re.escape(skill.strip()) or 'it'}))"
        r"?(?: (?:before|yet|at all|myself|so far))*"
    )
    no = [p.replace("{it}?", it) for p in _NOT_HAD]
    text = (note or "").replace("\u2019", "'")
    parts = [p.strip() for p in re.split(r"[,;:!\n]|\.(?!\w)", text) if p.strip()]
    if len(parts) == 1 and re.fullmatch(_WISH.replace("{it}?", it), parts[0], re.I):
        return False
    return not parts or not all(
        any(re.fullmatch(n, p, re.I) for n in no) for p in parts
    )


# "PostgreSQL (familiar)" or "Go - basic", as one entry of a list.
# ponytail: a limit written as a heading ("Familiar: PostgreSQL") is not read; the pack
# keeps CV category names, so it stays under that heading.
_NOTE = re.compile(
    r"\(([^()\n]{2,80})\)|" r"\s[-\u2013\u2014]\s*([A-Za-z ]{4,30})(?=[,;\n\"]|$)"
)
_ENTRY_END = re.compile(r"[,;:\n\"()\[\]{}|\u2022]")


def _limits(text: str) -> list[tuple[str, str]]:
    """(what is limited, the note) for each limiting note in `text`. Looks for the note
    first, then back to its name: the other way round, one long line freezes the app."""
    text, out, end, at = text or "", [], 0, 0
    while m := _NOTE.search(text, at):
        named = _ENTRY_END.split(text[end : m.start()].rstrip())[-1]
        named = " ".join(named.split())
        if named:
            note = (m[1] or m[2]).strip()
            if _LIMIT.search(note):
                out.append((named, note))
            end = at = m.end()
        else:  # a note on nothing: there may be an entry inside it
            end, at = m.start(), m.start() + 1
    return out


def skill_limit(item: str, text: str) -> str | None:
    """The limit `text` puts on this skill: "familiar" for "PostgreSQL (familiar)"."""
    want, size = _joined(_tokens(item)), len(_tokens(item))
    if not want:
        return None
    for named, note in _limits(text):
        parts = [named, *re.split(r"\s+(?:and|or)\s+|\s*[/&]\s*", named)]
        # the last words only: "I used Kubernetes (basic)" in a sentence
        keys = {_joined(_tokens(p)) for p in parts} | {_joined(_tokens(named)[-size:])}
        if want in keys:
            return note
    return None


_STRONG = {
    "strong", "expert", "expertise", "extensive", "deep", "advanced", "proficient",
    "proficiency", "mastery", "solid", "seasoned", "fluent",
}  # fmt: skip


def overclaims(text: str, master_text: str) -> list[str]:
    """Sentences that call a skill strong which the CV limits ("(familiar)")."""
    out = []
    for sentence in re.split(r"(?<=[.!?])\s+|\n", text or ""):
        tokens = _tokens(sentence)
        if _LIMIT.search(sentence) or not _STRONG & set(tokens):
            continue
        near = [
            (
                tokens[i + 1 : i + 5]
                if w not in ("expert", "expertise")
                else tokens[max(0, i - 2) : i] + tokens[i + 1 : i + 5]
            )
            for i, w in enumerate(tokens)
            if w in _STRONG
        ]
        if any(
            _joined(_tokens(p)) in _compacts(words, longest=_MAX_WINDOW)
            for named, _ in _limits(master_text)
            for p in re.split(r"\s+(?:and|or)\s+|\s*[/&]\s*", named)
            for words in near
        ):
            out.append(sentence.strip())
    return out


def split_by_text(terms: list[str], c: dict) -> tuple[list[str], list[str]]:
    """(matched, missing) from a coverage() result: matched = really in the text.
    An alternative the candidate did not need (the other one was enough) is neither."""
    found = set(c["in_cv"]) | set(c["in_letter"])
    skip = set(c.get("alternatives_not_needed") or [])
    terms = [t for t in terms if t not in skip]
    return [t for t in terms if t in found], [t for t in terms if t not in found]


def cv_text_of(content) -> str:
    parts = [content.tailored_summary or ""]
    for role in content.tailored_experience:
        parts += [b.text for b in role.bullets]
    for project in content.selected_projects:
        parts += list(project.bullets)
    for group in content.selected_skills:
        parts += list(group.items)
    return "\n".join(parts)


def letter_text_of(content) -> str:
    cl = content.cover_letter
    return "\n".join(
        [
            cl.strongest_match,
            cl.concrete_example,
            cl.why_this_job,
            cl.close,
        ]
    )


def _pct(n: int, total: int) -> int | None:
    return round(100 * n / total) if total else None


def coverage(
    terms: list[str],
    *,
    cv_text: str,
    letter_text: str,
    master_text: str,
    groups: list[list[str]] | None = None,
) -> dict:
    cv_tokens = _named_in(cv_text, _MAX_WINDOW)
    letter_tokens = _named_in(letter_text, _MAX_WINDOW)
    master_tokens = _named_in(master_text, _MAX_WINDOW)

    def has(term: str, pool: set[str]) -> bool:
        t = _tokens(term)
        return bool(t) and _in_pool(_joined(t), pool)

    # Alternatives ("MongoDB or PostgreSQL"): when the candidate has some of them, the others
    # are not required, so they stop counting as missing or as gaps.
    not_needed: list[str] = []
    for group in groups or []:
        members = [t for t in terms if t.lower() in {g.lower() for g in group}]
        have = [t for t in members if has(t, master_tokens)]
        if have:
            not_needed += [t for t in members if t not in have]
    terms = [t for t in terms if t not in not_needed]

    in_cv = [t for t in terms if has(t, cv_tokens)]
    # A letter that only admits "I have not used X" does not give you X: a term
    # counts in the letter only when your master CV really has it.
    in_letter = [t for t in terms if has(t, letter_tokens) and has(t, master_tokens)]
    either = set(in_cv) | set(in_letter)
    total = len(terms)
    return {
        "alternatives_not_needed": not_needed,
        "total": total,
        "in_cv": in_cv,
        "in_letter": in_letter,
        "cv_pct": _pct(len(in_cv), total),
        "letter_pct": _pct(len(in_letter), total),
        "combined_pct": _pct(len(either), total),
        # You have it, but neither document says it: fix by editing, no new facts needed.
        "missed_but_in_master": [
            t for t in terms if t not in either and has(t, master_tokens)
        ],
        # Not in your CV at all: a real gap, never to be faked.
        "true_gaps": [t for t in terms if not has(t, master_tokens)],
    }


# ── exact JD spelling in the shipped text ──────────────────────────────────────────


def jd_spelling(term: str, jd_text: str) -> str | None:
    """The term as the JD itself writes it (React.js, CI/CD), or None if the JD lacks it."""
    m = re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", jd_text or "", re.I)
    return m.group(0) if m else None


def _has_exact(form: str, text: str) -> bool:
    return bool(
        re.search(r"(?<!\w)" + re.escape(form) + r"(?!\w)", text or "")
    )  # case-sensitive


def variant_spans(form: str, text: str) -> list[tuple[int, int, str]]:
    """Spans of `text` that read as the same term as `form` (alias, case, punctuation,
    plural) but are spelled differently: Postgres for PostgreSQL, ReactJS for React.js.
    Plain evidence only: a tool that merely implies the term (GitHub Actions for CI/CD)
    is never a variant."""
    want = _joined(_tokens(form))
    if not want:
        return []
    toks = [
        (m.start(), m.end(), m.group(0).lower()) for m in _WORDS.finditer(text or "")
    ]
    out, i = [], 0
    n_form = len(_tokens(form))
    while i < len(toks):
        hit = None
        for n in range(min(n_form + 2, len(toks) - i), 0, -1):  # longest first
            key = _joined([t[2] for t in toks[i : i + n]])
            if n == 1 and (
                _is_react_native([t[2] for t in toks[i : i + 2]], 0)
                or _is_ordinary_word(text, toks[i][0], toks[i][1])
                or text[toks[i][0] : toks[i][1]] == "react"  # the verb
            ):
                continue
            if key == want:
                hit = (toks[i][0], toks[i + n - 1][1], n)
                break
        if hit:
            seen = text[hit[0] : hit[1]]
            if seen != form:
                out.append((hit[0], hit[1], seen))
            i += hit[2]
        else:
            i += 1
    return out


def _plural_only(a: str, b: str) -> bool:
    a, b = a.lower().rstrip("s"), b.lower().rstrip("s")
    return a == b


def spelling_mismatches(
    terms: list[str], jd_text: str, cv_text: str, master_text: str
) -> list[tuple[str, str]]:
    """(variant in the CV, the JD's spelling) for each JD term the master CV truly has,
    the CV text names under another spelling, and never in the JD's own spelling."""
    out = []
    for term in terms:
        form = jd_spelling(term, jd_text)
        if not form or _has_exact(form, cv_text):
            continue
        t = _tokens(form)
        if not t or _joined(t) not in _named_in(
            master_text, max(len(t) + 1, _MAX_WINDOW)
        ):
            continue  # the CV does not truly have it: never respell into a claim
        spans = variant_spans(form, cv_text)
        # a plain lower-case word the JD wrote in a sentence ("presenting") is not a spelling to copy
        spans = [
            sp
            for sp in spans
            if not (sp[2].lower() == form.lower() and form == form.lower())
        ]
        # singular/plural of an ordinary lower-case word is grammar, not a keyword spelling
        spans = [
            sp
            for sp in spans
            if not (form == form.lower() and _plural_only(sp[2], form))
        ]
        if spans:
            out.append((spans[0][2], form))
    return out


def respell(
    text: str, variant: str, form: str, *, once: bool = False, allow_plural: bool = True
) -> tuple[str, int]:
    """Replace spans of `text` that read as `form` but are spelled `variant` with `form`."""
    if not allow_plural and _plural_only(variant, form):
        return text, 0
    spans = [sp for sp in variant_spans(form, text) if sp[2] == variant]
    if once:
        spans = spans[:1]
    for a, b, _ in reversed(spans):
        text = text[:a] + form + text[b:]
    return text, len(spans)


def traced_skill_misses(
    skill_items: list[str], master_skill_items: list[str], prose: str
) -> list[str]:
    """Real master skills that bullets or summary name but the Skills list lacks."""
    have = {
        _joined(_tokens(i)) for i in skill_items
    }  # alias-aware: Postgres is PostgreSQL
    return [
        item
        for item in master_skill_items
        if _joined(_tokens(item)) not in have and skill_in_text(item, prose)
    ]


def with_master_skills(
    terms: list[str], jd_text: str, skill_items: list[str]
) -> list[str]:
    """Add the candidate's own skills that the JD names, so the term list does not depend on
    which words the model happened to list (a run that listed only duties scored 20%).
    """
    have = {_joined(_tokens(t)) for t in terms}
    extra = [
        s
        for s in skill_items
        if isinstance(s, str)
        and s.strip()
        and skill_in_text(s, jd_text or "")
        and _joined(_tokens(s)) not in have
    ]
    return list(terms) + extra


# ── What counts as a term: tools, skills, named methods, certifications ──────────────────
_DUTY_VERBS = {
    "build",
    "building",
    "manage",
    "managing",
    "develop",
    "developing",
    "report",
    "reporting",
    "brief",
    "briefing",
    "lead",
    "leading",
    "deliver",
    "delivering",
    "support",
    "supporting",
    "work",
    "working",
    "ensure",
    "ensuring",
    "own",
    "owning",
    "drive",
    "driving",
    "create",
    "creating",
    "maintain",
    "maintaining",
    "present",
    "presenting",
    "analyse",
    "analyze",
    "analysing",
    "analyzing",
    "write",
    "writing",
    "design",
    "designing",
    "run",
    "running",
    "collaborate",
    "collaborating",
    "partner",
    "partnering",
    "monitor",
    "monitoring",
    "improve",
    "improving",
    "identify",
    "identifying",
    "provide",
    "providing",
    "coordinate",
    "coordinating",
    "prepare",
    "preparing",
    "plan",
    "planning",
    "track",
    "tracking",
}
_DUTY_NOUNS = {
    "performance",
    "campaign",
    "campaigns",
    "role",
    "roles",
    "team",
    "teams",
    "stakeholder",
    "stakeholders",
    "customer",
    "customers",
    "business",
    "requirements",
    "requirement",
    "results",
    "insights",
    "goals",
    "strategy",
    "responsibilities",
    "duties",
    "experience",
    "years",
    "ability",
    "skills",
    "knowledge",
    "environment",
    "culture",
    "company",
}
# Named methods that are real keywords even though they are lower-case common words.
_METHODS = {
    "agile",
    "scrum",
    "kanban",
    "lean",
    "six sigma",
    "a/b testing",
    "ab testing",
    "etl",
    "machine learning",
    "deep learning",
    "data modeling",
    "data modelling",
    "data analysis",
    "data visualisation",
    "data visualization",
    "project management",
    "product management",
    "unit testing",
    "test automation",
    "code review",
    "tdd",
    "ci/cd",
    "devops",
    "seo",
    "sem",
    "statistics",
    "forecasting",
    "regression",
    "nlp",
    "computer vision",
    "financial modelling",
    "financial modeling",
    "market research",
    "customer segmentation",
    "web analytics",
}
_CERT = re.compile(
    r"\b(certified|certification|certificate|chartered|accredited)\b", re.I
)


def _is_title(term: str, title: str) -> bool:
    t, ti = _joined(_tokens(term)), _joined(_tokens(title))
    return bool(
        t and ti and (t == ti or t in ti and len(_tokens(term)) >= 2 or ti in t)
    )


def is_skill_term(
    term: str, *, jd_text: str, title: str, own_skills: list[str]
) -> bool:
    """A term is a tool, skill, named method or certification. Duty phrases ("build
    dashboards", "campaign performance") and the job title are not."""
    low = term.lower().strip()
    words = low.split()
    if title and _is_title(term, title):
        return False
    if any(skill_in_text(term, s) for s in own_skills if isinstance(s, str)):
        return True
    if low in _METHODS or _CERT.search(term):
        return True
    if len(words) == 1 and low in _DUTY_NOUNS:
        return False  # "stakeholders", "experience", "team" are not skills
    if len(words) > 1 and (words[0] in _DUTY_VERBS or words[0].endswith("ing")):
        return False
    if len(words) > 1 and any(w in _DUTY_NOUNS for w in words):
        # "Google Analytics", "Power BI" are named things: written capitalised in the JD
        m = re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", jd_text or "", re.I)
        seen = m.group(0) if m else term
        return all(
            w[:1].isupper() or w[:1].isdigit() for w in seen.split() if len(w) > 2
        )
    return True


def skill_terms(
    terms: list[str],
    *,
    jd_text: str,
    title: str = "",
    own_skills: list[str] | None = None,
) -> list[str]:
    return [
        t
        for t in terms
        if is_skill_term(t, jd_text=jd_text, title=title, own_skills=own_skills or [])
    ]
