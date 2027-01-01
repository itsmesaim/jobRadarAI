"""Every CV bullet, summary sentence and letter sentence must rest on a fact in the input.

Each fact gets an ID. A model call names the IDs behind each claim, code rejects
missing or unknown ones and catches added ownership, scope, purpose, outcomes,
numbers and durations, and a second model call judges what code cannot. A
rejected claim is rewritten once; failing again, a bullet returns to the input
text and a sentence is dropped. Without the model, the code rules still run."""

from __future__ import annotations

import re
import time

from pydantic import BaseModel

from services.jd_text import fit_jd
from services.language import looks_english
from services.roles import match_roles
from services.prompt_safety import fence
from services.cover_letter import LENGTH_RULE
from services.markets import spelling_rule
from services import keyword_coverage

LETTER_FIELDS = ("strongest_match", "concrete_example", "why_this_job", "close")
MIN_LETTER_WORDS = 180  # aimed for: below it the letter is rewritten once
SENDABLE_LETTER_WORDS = 90  # the floor check_pack already uses

ATTRIBUTE_SYSTEM = (
    "For every claim, list the IDs of the facts it rests on. Use only IDs from FACTS. "
    "A bullet cites facts of its own job or project. J facts describe the job and A "
    "and A2 are what the candidate wants: neither is experience. A letter sentence about the job, or "
    "asking to talk about its work, cites the J or A facts it draws on. Cite nothing when "
    "no fact supports the claim."
)
CHECK_SYSTEM = (
    "Compare each claim only with its own SOURCES. List a problem for every scope, "
    "ownership, purpose, outcome, number or duration that the claim adds and the sources "
    "do not state. Plain rewording is not a problem, nor is a shorter name for the same "
    "work. A job's or project's listed technologies were used in it, each in the part "
    "that kind of tool serves. A sentence about the job, or about what the candidate "
    "wants or offers to do, is fine if it adds no experience. Titles and dates in the "
    "sources may be stated as they are. Sources may be in another language: a faithful "
    "translation is not a problem. Return one entry for every claim, with an empty "
    "problems list when it is supported.\n"
    "duties: for every duty or requirement of the job that the claim says or implies the "
    "candidate has done, meets or overlaps with, give the duty and the ID of the CV fact "
    "that shows it. J and A facts describe the job and wishes, so they never show it. "
    "Leave source_id empty when nothing shows it. Take each item of a list separately, "
    "with all its qualifying words: a fact that shows only part of a duty does not show it."
    " A present tense claim about work from a job whose dates have ended is a problem, even if the fact is true."
)
REWRITE_SYSTEM = (
    "Rewrite each rejected claim so that it says only what its SOURCES state. Keep the "
    "voice. Add no ownership, scope, purpose, outcome, number or duration. Do not claim "
    "mentoring, code review or product manager work the sources do not state. Write as "
    "the candidate and never mention sources, facts or IDs."
    " Work from a job that has ended is in the past tense; present tense is only for a role that runs to Present."
)


LETTER_SYSTEM = (
    "Write the cover letter again using only FACTS. strongest_match opens with the "
    "strongest match for the job; concrete_example proves it; why_this_job names work "
    "from the posting; close is one specific sentence. First person, plain words. Add no "
    "ownership, scope, purpose, outcome, number, duration or experience the facts do not "
    "state, never mention facts or IDs, and repeat nothing. "
    + LENGTH_RULE
    + " A2, when present, is what the candidate asked this letter to say: say it in their voice "
    "if it is about them, and never as experience."
    " Use each CV fact in one sentence only, and say you match a duty only when a CV "
    "fact shows it. Never write a sentence or paragraph that only repeats what the posting "
    "asks for. Keep what the job asks and what you did in separate sentences, and "
    "never sum up that your work covers it all."
    " Work from a job that has ended is in the past tense; present tense is only for a role that runs to Present."
    " Never mention a gap, a missing skill or something you are still learning. No stock "
    "phrases (excited to apply, team player, passionate about, great fit, proven track "
    "record, look forward to). No dashes between clauses."
)


class ClaimSources(BaseModel):
    claim_id: str
    source_ids: list[str]


class Attribution(BaseModel):
    claims: list[ClaimSources]


class Duty(BaseModel):
    duty: str
    source_id: str


class Verdict(BaseModel):
    claim_id: str
    problems: list[str]
    duties: list[Duty] = []


class Verdicts(BaseModel):
    claims: list[Verdict]


class Rewrite(BaseModel):
    claim_id: str
    text: str


class Rewrites(BaseModel):
    claims: list[Rewrite]


class LetterRewrite(BaseModel):
    strongest_match: str
    concrete_example: str
    why_this_job: str
    close: str


def letter_words(letter) -> int:
    return len(" ".join(getattr(letter, f) for f in LETTER_FIELDS).split())


def fact_sheet(user: dict, job: dict, note: str = "") -> dict[str, str]:
    cv = (user.get("cv") or {}).get("structured") or {}
    facts: dict[str, str] = {}
    if cv.get("summary"):
        facts["S"] = cv["summary"]
    for n, e in enumerate(cv.get("experience") or [], 1):
        facts[f"E{n}"] = (
            f"{e.get('title') or ''} at {e.get('company') or ''}, "
            f"{e.get('start') or ''} to {e.get('end') or ''}"
        )
        for i, b in enumerate(e.get("bullets") or [], 1):
            facts[f"E{n}.{i}"] = b
    for n, p in enumerate(cv.get("projects") or [], 1):
        facts[f"P{n}"] = (
            f"{p.get('name')}: {p.get('description') or ''} "
            f"({', '.join(p.get('tech') or [])})"
        )
        for i, b in enumerate(p.get("bullets") or [], 1):
            facts[f"P{n}.{i}"] = b
    for n, g in enumerate(cv.get("skills") or [], 1):
        if isinstance(g, dict):
            facts[f"K{n}"] = f"{g.get('category')}: {', '.join(g.get('items') or [])}"
    for n, d in enumerate(cv.get("education") or [], 1):
        facts[f"D{n}"] = " ".join(str(v) for v in d.values() if v)
    for n, c in enumerate(cv.get("certifications") or [], 1):
        facts[f"C{n}"] = str(c)
    for n, lang in enumerate(cv.get("languages") or [], 1):
        facts[f"L{n}"] = str(lang)
    for n, s in enumerate(cv.get("other_sections") or [], 1):
        for i, item in enumerate(s.get("items") or [], 1):
            facts[f"X{n}.{i}"] = f"{s.get('title') or 'Other'}: {item}"
    # Experience the user confirmed themselves (Settings, or the Accept card in chat).
    for n, (skill, text) in enumerate((user.get("skill_overrides") or {}).items(), 1):
        if keyword_coverage.shows_experience(str(text), str(skill)):
            facts[f"O{n}"] = f"{skill}: {text}"
    if (user.get("about_me") or "").strip():
        facts["A"] = user["about_me"].strip()
    if note.strip():  # what the user asked for in this letter: a wish, like A
        facts["A2"] = note.strip()
    lines = [job.get("title"), job.get("company"), job.get("location")]
    lines += fit_jd(job.get("full_text")).split("\n")
    for n, line in enumerate((x.strip() for x in lines if x and x.strip()), 1):
        facts[f"J{n}"] = line
    return facts


# One pattern per idea: a claim may use it only if a cited source uses it too, so
# "reduced" is fine where the source says "cutting".
_ADDED = {
    "scope": r"end[- ]to[- ]end",
    "ownership": r"(?<!\bmy )(?<!\bits )(?<!\btheir )\bown(?:s|ed|er|ers|ership|ing)?\b",
    "sole credit": r"\bsole(?:ly)?\b|single[- ]handed",
    "leadership": r"\b(?:lead|leads|led|leading|headed|managed|managing)\b",
    "full pipeline": r"through to|all the way",
    "breadth": r"\b(?:entire|whole|every|full[- ]stack)\b",
    "purpose": r"\bso (?:that|they|it|we|you|changes|teams?|users?)\b|\bin order to\b"
    r"|\bto (?:ensure|enable|allow|measure|check|compare|track|catch|connect|standardi[sz]e)\b|\bbefore (?:merg|releas|deploy|shipp)\w*",
    "trailing effect": r",\s*(?:and\s+)?(?:shaping|giving|helping|making|letting|allowing"
    r"|enabling|supporting|ensuring|keeping|driving)\b",
    "comparison": r"\binstead of\b|\brather than\b|\bby eye\b",
    "outcome": r"\bresult(?:s|ed|ing) in\b|\bdirectly\b",
    # A fall in harm or run time is an improvement, and precepting is mentoring.
    "change in a measure": r"\b(?:improv|increas|boost|accelerat|optimi[sz]|reduc|cut|lower|shorten)\w*",
    "mentoring": r"\b(?:mentor|coach|precept)\w*",
    "production use": r"\bproduction\b",
    "personal time": r"\b(?:own|spare|free) time\b|\b(?:side|personal|hobby) project",
    "code review": r"\bcode[- ]review\w*|\breview(?:ed|ing|s)? (?:\w+ )?code\b",
    "product managers": r"\bproduct managers?\b",
}
_WORDS = "two three four five six seven eight nine ten eleven twelve".split()
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*|\b(?:" + "|".join(_WORDS) + r")\b")
_YEARS = re.compile(r"(\d+|" + "|".join(_WORDS) + r")\+? years?")
_FIRST_PERSON = re.compile(r"\b(?:i|i'm|i've|my)\b")
_LEAKED = re.compile(r"\b(?:my|the) sources\b|\bsource ids?\b")


def _numbers(text: str) -> set[str]:
    return {
        str(_WORDS.index(n) + 2) if n in _WORDS else n.replace(",", "")
        for n in _NUMBER.findall(text.lower())
    }


def _tools(facts: dict) -> list[str]:
    """Skill and project technology names the input lists."""
    out = []
    for key, text in facts.items():
        if key[0] == "K":
            out += text.split(": ", 1)[-1].split(", ")
        elif re.fullmatch(r"P\d+", key):
            out += text.rsplit("(", 1)[-1].rstrip(")").split(", ")
    return [t for t in out if t]


def _named(tool: str, text: str) -> bool:
    return bool(re.search(rf"(?<!\w){re.escape(tool)}(?!\w)", text, re.I))


_ROLE = (
    r"(?:engineer|developer|architect|manager|lead|director|analyst|consultant|designer"
    r"|scientist|administrator|officer|specialist|head|nurse|teacher|accountant)"
)
_RANKS = {
    "senior",
    "lead",
    "principal",
    "staff",
    "chief",
    "head",
    "manager",
    "director",
}
_TITLE = rf"((?:(?!(?:of|to|for|with|on|in|and|by)\b)[\w+#./-]+\s+){{0,3}}?{_ROLE})\b"
# Only wording that says the candidate holds or held the title.
_HELD = re.compile(
    rf"(?:^as|\bI (?:was|am|(?:have )?(?:worked|served|joined) as)"
    rf"|\bmy (?:role|time|job|work|position) as)\s+(?:(?:an?|the)\s+)?{_TITLE}",
    re.I,
)
_HEADLINE = re.compile(rf"^{_TITLE}\s+(?:with|who)\b", re.I)  # a summary's opening


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z]+", text.lower().replace("developer", "engineer")))


def _unlisted_titles(text: str, kind: str, facts: dict) -> list[str]:
    """Job titles the sentence gives the candidate that no CV title covers."""
    listed = [
        _words(v.split(" at ")[0]) for k, v in facts.items() if re.fullmatch(r"E\d+", k)
    ]
    listed += [_words(v) for k, v in facts.items() if k[0] in "SADCO"]
    found = _HELD.findall(text)
    if kind == "summary":
        found += _HEADLINE.findall(text)
    out = []
    for title in found:
        said = _words(title)
        noun = _words(title.split()[-1])
        if not any(noun <= t and said & _RANKS <= t for t in listed):
            out.append(f"gives a job title the CV does not list: {title}")
    return out


def code_problems(text: str, kind: str, ids: list[str], facts: dict) -> list[str]:
    if not ids:
        return ["no source ID"]
    unknown = [i for i in ids if i not in facts]
    if unknown:
        return [f"unknown source ID: {', '.join(unknown)}"]
    if kind != "letter" and any(i[0] in "JA" for i in ids):
        if all(i[0] in "JA" for i in ids):
            return ["a CV claim cannot rest on the job or on wishes"]
    posting = [v for k, v in facts.items() if k[0] == "J"]
    checked = text
    if kind == "letter":  # quoting the job's title or employer claims nothing
        for name in re.findall(r"(?:[A-Z][\w'-]*|\d+)(?: (?:[A-Z][\w'-]*|\d+))+", text):
            if any(name in line for line in posting):
                checked = checked.replace(name, " ")
    low = checked.lower()
    # The note is an instruction, never proof of anything in the CV.
    support = [facts[i] for i in ids if i[0] != "J" and (kind == "letter" or i != "A2")]
    known = " ".join(support).lower()
    cited_job = " ".join(facts[i] for i in ids if i[0] == "J").lower()
    # Only a sentence with no "I" in it may repeat the job's words: a sentence about the
    # candidate is held to the candidate's own facts.
    about_job = kind == "letter" and not _FIRST_PERSON.search(low)
    said = f"{known} {cited_job}" if about_job else known
    # The word lists are English: they cannot tell a translation from an addition, so then
    # only figures are compared here and the model's check does the rest.
    readable = looks_english(" ".join(v for k, v in facts.items() if k[0] in "SEPX"))
    if about_job:
        readable = readable and looks_english(" ".join(posting))
    problems = [
        f"adds {name}"
        for name, pattern in _ADDED.items()
        if readable and re.search(pattern, low) and not re.search(pattern, said)
    ]
    # A letter or summary may describe a job it cites with any of that job's lines.
    numbered = known
    if kind != "bullet":
        heads = {i.split(".")[0] for i in ids if "." in i}
        numbered += (
            " "
            + " ".join(v for k, v in facts.items() if k.split(".")[0] in heads).lower()
        )
    if about_job:
        numbered += " " + cited_job
    new = _numbers(low) - _numbers(numbered)
    if not readable:  # "fünf Jahre" is "five years"
        new = {n for n in new if n in low}
    if new:
        problems.append(f"adds number {', '.join(sorted(new))}")
    if kind != "bullet" and readable:
        problems += _unlisted_titles(text, kind, facts)
    if _LEAKED.search(low):
        problems.append("talks about the checking, not about the candidate")
    if kind == "bullet":  # a skills list does not say what was done in this job
        done = " ".join(facts[i] for i in ids if i[0] in "EPS")
        # Literal names only: "FastAPI implies REST" is exactly the kind of addition.
        problems += [
            f"adds tool {tool}"
            for tool in dict.fromkeys(_tools(facts))
            if _named(tool, text) and not _named(tool, done)
        ]
    for clause in re.split(r"[,;:]| and | which | where ", text):
        for years in _YEARS.findall(clause.lower()) if readable else ():
            same = " ".join(s for s in support if _numbers(years) & _numbers(s))
            for tool in _tools(facts):
                if keyword_coverage.skill_in_text(
                    tool, clause
                ) and not keyword_coverage.skill_in_text(tool, same):
                    problems.append(f"adds duration: {years} years of {tool}")
    return problems


# Words that say nothing by themselves, so sharing one with the note means nothing.
_PLAIN = frozenset(
    "a about all also am an and are as at be been but by can could did do for from had has "
    "have he her his i if in into is it its let letter like ll m me mention more my not of "
    "on or our please s say she so t tell that the their them they this to us ve was we were "
    "what when which who will with would write you your".split()
)


def _content_words(text: str) -> set[str]:
    words = set(re.findall(r"[\w+#]+", text.replace("\u2019", "'").lower()))
    return (words | _numbers(text)) - _PLAIN - set(_WORDS)


def rests_on_note(text: str, ids: list[str], facts: dict) -> bool:
    """True when this sentence rests on the user's note for the letter and the CV does not
    show all of it: the user confirms it. The checker named the note as a source, or the
    sentence has a word that only the note has, or what it takes from the note is spread
    over different CV lines: "built" in one and "payment service" in another do not show
    "I built the payment service". When unsure, True: one click too many is better than a
    false claim."""
    if "A2" not in facts:
        return False
    # Each CV line with its heading, so "at Acme" counts for every line of that job.
    lines = [
        _content_words(f"{facts.get(k.split('.')[0], '')} {v}")
        for k, v in facts.items()
        if k[0] != "J" and k != "A2"
    ]
    own = set().union(*lines)
    tools = _content_words(" ".join(_tools(facts)))

    def spread(words: set[str]) -> bool:
        # ponytail: compares words, not meaning, so one line with all the words passes
        # ("Built tests for the payment service"). Needs a model call to do better.
        # Naming only listed skills is fine, whichever groups they are in.
        return not words <= tools and not any(words <= line for line in lines)

    said = _content_words(text)
    if "A2" in ids:
        return not any(i[0] not in "JA" for i in ids) or spread(said)
    from_note = _content_words(facts["A2"])
    if not _FIRST_PERSON.search(text.lower()):  # about the job, in the job's words
        from_note -= _content_words(
            " ".join(v for k, v in facts.items() if k[0] == "J")
        )
    return bool(said & (from_note - own)) or spread(said & from_note)


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+", (text or "").strip()) if s]


def _claims(content, user: dict) -> list[dict]:
    cv = (user.get("cv") or {}).get("structured") or {}

    def ids_of(prefix, entries, key, name):
        out = []
        for n, entry in enumerate(entries or [], 1):
            if (entry.get(key) or "").strip().lower() == name.strip().lower():
                out += [f"{prefix}{n}"] + [
                    f"{prefix}{n}.{i}"
                    for i in range(1, len(entry.get("bullets") or []) + 1)
                ]
        return out

    claims = []

    def add(letter, kind, slot, text, own=None):
        n = sum(c["id"].startswith(letter) for c in claims)
        claims.append(
            {"id": f"{letter}{n}", "kind": kind, "slot": slot, "text": text, "own": own}
        )

    jobs = cv.get("experience") or []
    matched = match_roles(content.tailored_experience, jobs)
    for r, (role, j) in enumerate(zip(content.tailored_experience, matched)):
        own = (
            []
            if j is None
            else [f"E{j + 1}"]
            + [f"E{j + 1}.{i}" for i in range(1, len(jobs[j].get("bullets") or []) + 1)]
        )
        for i, b in enumerate(role.bullets):
            add("b", "bullet", ("role", r, i), b.text, own)
    for p, project in enumerate(content.selected_projects):
        own = ids_of("P", cv.get("projects"), "name", project.name)
        for i, b in enumerate(project.bullets):
            add("b", "bullet", ("project", p, i), b, own)
    for i, s in enumerate(_sentences(content.tailored_summary)):
        add("s", "summary", ("summary", i), s)
    for field in LETTER_FIELDS:
        for i, s in enumerate(_sentences(getattr(content.cover_letter, field))):
            add("l", "letter", (field, i), s)
    return claims


def _norm(text: str) -> str:
    return text.strip().rstrip(".").lower()


def _problems(claim: dict, text: str, facts: dict) -> list[str]:
    ids = claim["ids"]
    out = code_problems(text, claim["kind"], ids, facts)
    if claim["own"] is not None and ids:
        if not any(i in claim["own"] for i in ids):
            out.append("cites another job or project")
    return out


def _listing(claims: list[dict], facts: dict, texts: dict, why: dict | None = None):
    out = []
    for c in claims:
        ids = [i for i in c["ids"] if i in facts] or (c["own"] or [])
        sources = "\n".join(
            f"  {i}{' (the job, not the candidate)' if i[0] == 'J' else ''}: {facts[i]}"
            for i in ids
            if i in facts
        )
        reason = f"\nREJECTED FOR: {'; '.join(why[c['id']])}" if why else ""
        out.append(
            f"CLAIM {c['id']}: {texts[c['id']]}{reason}\nSOURCES:\n{sources or '  (none)'}"
        )
    return fence("CLAIMS AND SOURCES", "\n\n".join(out))


async def ground(content, *, user: dict, job: dict, ask, faults=None, note: str = ""):
    """(content with only supported claims, report). `ask(schema, system, human, step)`
    returns the parsed object or None. `faults(content)` lists what the quality gate
    finds in the letter: a rewrite with more of them is not used."""
    started = time.monotonic()
    facts = fact_sheet(user, job, note)
    spelling = spelling_rule(job)
    claims = _claims(content, user)
    calls = 0

    async def call(schema, system, human, step):
        nonlocal calls
        calls += 1
        try:
            return await ask(schema, system, human, step)
        except Exception as exc:
            print(f"[claim_check] {step} failed: {type(exc).__name__}: {exc}")
            return None

    # A claim copied word for word from a fact needs no check.
    exact = {_norm(t): i for i, t in facts.items() if i[0] in "SEP"}
    open_claims = []
    for c in claims:
        source = exact.get(_norm(c["text"]))
        if source and (c["own"] is None or source in c["own"]):
            c["ids"] = [source]
        else:
            open_claims.append(c)

    mode = "model+code"
    texts = {c["id"]: c["text"] for c in claims}
    listing = "\n".join(f"{k}: {v}" for k, v in facts.items())

    unchecked: set[str] = set()  # texts the checker never answered for

    async def judge(batch, step, texts):
        nonlocal mode
        found = {}
        for _ in range(2):  # a claim left out of the answer is asked about once more
            if not batch or mode == "code_only":
                return found
            out = await call(
                Verdicts, CHECK_SYSTEM, _listing(batch, facts, texts), step
            )
            if out is None:
                mode = "code_only"
                return found
            for v in out.claims:
                unshown = [
                    f"claims the job duty '{d.duty}' with no CV source"
                    for d in v.duties
                    if d.source_id not in facts or d.source_id[0] in "JA"
                ]
                if v.problems or unshown:
                    found[v.claim_id] = v.problems + unshown
            answered = {v.claim_id for v in out.claims}
            batch = [c for c in batch if c["id"] not in answered]
        unchecked.update(texts[c["id"]] for c in batch)
        return found

    async def check(batch, texts, step=""):
        """Sources, code rules, then the model. Returns {claim id: reasons}."""
        nonlocal mode
        if not batch:
            return {}
        asked = "\n".join(f"{c['id']} ({c['kind']}): {c['text']}" for c in batch)
        found = await call(
            Attribution,
            ATTRIBUTE_SYSTEM,
            f"{fence('FACTS', listing)}\n\nCLAIMS:\n{asked}",
            f"{step}attribute",
        )
        if found is None:
            mode = "code_only"
        by_id = {x.claim_id: x.source_ids for x in found.claims} if found else {}
        why = {}
        for c in batch:
            ids = by_id.get(c["id"], [])
            # Citing a line of a job or project cites its title, employer and stack too.
            heads = [i.split(".")[0] for i in ids if "." in i]
            c["ids"] = list(dict.fromkeys(ids + [h for h in heads if h in facts]))
            if c["kind"] != "letter":  # the note is no source for a line of the CV
                c["ids"] = [i for i in c["ids"] if i != "A2"]
            if found is None:  # no model: every fact this claim is allowed to use
                c["ids"] = c["own"] or [k for k in facts if k[0] != "J"]
                c["guessed"] = True
            if problems := _problems(c, c["text"], facts):
                why[c["id"]] = problems
        why.update(
            await judge(
                [c for c in batch if c["id"] not in why], f"{step}verify", texts
            )
        )
        return why

    why = await check(open_claims, texts)

    rejected = [c for c in claims if c["id"] in why]
    new_texts: dict[str, str] = {}
    if rejected and mode == "model+code":
        out = await call(
            Rewrites,
            REWRITE_SYSTEM,
            f"{spelling}\n\n{_listing(rejected, facts, texts, why)}",
            "regenerate",
        )
        retry = {x.claim_id: x.text.strip() for x in out.claims} if out else {}
        again = []
        for c in rejected:
            text = retry.get(c["id"])
            if not text:
                continue
            if not [i for i in c["ids"] if i in facts]:
                c["ids"] = c["own"] or []
            c["ids"] = [i for i in c["ids"] if i in facts]
            if not _problems(c, text, facts):
                new_texts[c["id"]] = texts[c["id"]] = text
                again.append(c)
        for cid in await judge(again, "reverify", texts):
            new_texts.pop(cid, None)

    report, final = [], {c["slot"]: c["text"] for c in claims}
    used = {_norm(c["text"]) for c in claims if c["id"] not in why}
    for c in rejected:
        outcome, replacement = "rewritten", new_texts.get(c["id"])
        if replacement is None:
            outcome, replacement = "dropped", None
            if c["kind"] == "bullet":
                pool = [facts[i] for i in c["own"] if "." in i]
                cited = [facts[i] for i in c["ids"] if i in pool or i in c["own"]]
                words = set(re.findall(r"\w+", c["text"].lower()))
                for source in sorted(
                    pool,
                    key=lambda s: (
                        s in cited,
                        len(words & set(re.findall(r"\w+", s.lower()))),
                    ),
                    reverse=True,
                ):
                    if _norm(source) not in used:
                        outcome, replacement = "original text", source
                        break
        if replacement:
            used.add(_norm(replacement))
        final[c["slot"]] = replacement
        report.append(
            {
                "claim": c["text"],
                "where": c["slot"][0],
                "source_ids": c["ids"],
                "reasons": why[c["id"]],
                "outcome": outcome,
                "replacement": replacement,
            }
        )

    def removed(c, text, reason):
        report.append(
            {
                "claim": text,
                "where": c["slot"][0],
                "source_ids": c.get("ids", []),
                "reasons": [reason],
                "outcome": "dropped",
                "replacement": None,
            }
        )

    async def tidy(batch, final, step=""):
        """No paragraph restating the posting, no point made twice, no sentence
        left pointing at one that is gone. Returns the repeats dropped."""
        for c in batch:
            text = final.get(c["slot"])
            if c["kind"] == "letter" and text and _restates_posting(c, text):
                final[c["slot"]] = None
                removed(c, text, "only restates the posting")
        repeats = _once(batch, final)
        orphans = _orphans(batch, dict(final), {})
        fixes = {}
        if orphans and mode == "model+code":
            listed = {c["id"]: t for c, t in orphans}
            out = await call(
                Rewrites,
                MEND_SYSTEM,
                f"{spelling}\n\n"
                + _listing([c for c, _ in orphans], facts, {**texts, **listed}),
                f"{step}mend",
            )
            for x in out.claims if out else []:
                claim = next((c for c, _ in orphans if c["id"] == x.claim_id), None)
                text = x.text.strip()
                if (
                    claim
                    and text
                    and not _POINTS_BACK.search(text)
                    and not _restates_posting(claim, text)
                    and not _problems(claim, text, facts)
                ):
                    fixes[x.claim_id] = texts[x.claim_id] = text
            checked = [c for c, _ in orphans if c["id"] in fixes]
            for cid in await judge(checked, f"{step}mend_verify", texts):
                fixes.pop(cid, None)
        for c, text in _orphans(batch, final, fixes):
            if c["id"] not in fixes:
                removed(c, text, "depended on a removed sentence")
        return repeats

    repeats = await tidy(claims, final)
    out = _rebuild(content, user, final)

    letter = {"rewritten": False, "words": 0, "needs_edits": False}
    sources: dict[str, list[str]] = {}

    def sources_of(c) -> list[str]:
        # With no model every fact was allowed: that does not say the note was used.
        return [i for i in c.get("ids", []) if i != "A2" or not c.get("guessed")]

    had_letter = letter_words(content.cover_letter) > 0

    def weak(cl) -> bool:
        return not cl.strongest_match or letter_words(cl) < MIN_LETTER_WORDS

    if had_letter and weak(out.cover_letter) and mode == "model+code":
        avoid = "\n".join(f"- {r['claim']} ({'; '.join(r['reasons'])})" for r in report)
        new = await call(
            LetterRewrite,
            LETTER_SYSTEM,
            f"{spelling}\n\n{fence('FACTS', listing)}\n\nAlready rejected, do not repeat:\n{avoid or '(none)'}",
            "letter_rewrite",
        )
        if new:
            draft = out.model_copy(deep=True)
            for field in LETTER_FIELDS:
                setattr(draft.cover_letter, field, getattr(new, field).strip())
            batch = [c for c in _claims(draft, user) if c["kind"] == "letter"]
            for c in batch:
                source = exact.get(_norm(c["text"]))
                c["ids"] = [source] if source else []
            to_check = [c for c in batch if not c["ids"]]
            bad = await check(to_check, {c["id"]: c["text"] for c in batch}, "letter_")
            # No second rewrite: what fails now is dropped.
            kept = {c["slot"]: None if c["id"] in bad else c["text"] for c in batch}
            before = len(report)
            texts.update({c["id"]: c["text"] for c in batch})
            await tidy(batch, kept, "letter_")
            tidied = report[before:]
            del report[before:]
            for field in LETTER_FIELDS:
                parts = [
                    kept[(field, i)]
                    for i in range(len(_sentences(getattr(draft.cover_letter, field))))
                ]
                setattr(draft.cover_letter, field, " ".join(p for p in parts if p))
            report += tidied + [
                {
                    "claim": c["text"],
                    "where": "letter rewrite",
                    "source_ids": c["ids"],
                    "reasons": bad[c["id"]],
                    "outcome": "dropped",
                    "replacement": None,
                }
                for c in batch
                if c["id"] in bad
            ]
            for c in batch:
                if text := kept.get(c["slot"]):
                    sources[_norm(text)] = sources_of(c)
            score = lambda cl: (bool(cl.strongest_match), letter_words(cl))
            worse = faults is not None and len(faults(draft)) > len(faults(out))
            if score(draft.cover_letter) > score(out.cover_letter) and not worse:
                out, letter["rewritten"] = draft, True
    for c in claims:
        text = final.get(c["slot"])
        if text:
            sources[_norm(text)] = sources_of(c)
    if had_letter:
        letter["words"] = letter_words(out.cover_letter)
        # Short is fine when the facts are thin; no opening or too short to send is not.
        letter["needs_edits"] = (
            not out.cover_letter.strongest_match
            or letter["words"] < SENDABLE_LETTER_WORDS
        )
        if letter["needs_edits"]:
            out.honest_notes = list(out.honest_notes) + [
                f"Your cover letter needs editing before you send it: {letter['words']} words"
                + ("" if out.cover_letter.strongest_match else " and no opening")
                + ". Only statements your CV supports were kept."
            ]

    return out, {
        "unchecked": [c["text"] for c in _claims(out, user) if c["text"] in unchecked],
        "mode": mode,
        "checked": len(claims),
        "rejected": report,
        "letter": letter,
        "repeats_dropped": repeats,
        "sources": sources,
        "model_calls": calls,
        "seconds": round(time.monotonic() - started, 1),
    }


# A sentence opening like this points back at the sentence before it.
_POINTS_BACK = re.compile(
    r"^(?:it|its|they|their|this|that|these|those|there|both|such|also|which|"
    r"as a result|since then|(?:before|after) that|"
    r"(?:in|from|on|for|with|during) (?:this|that|these|those|which))\b",
    re.I,
)
MEND_SYSTEM = (
    "Each sentence below lost the sentence before it, so it now points at nothing. Reword "
    "it to stand on its own, using only what it and its sources say. Return an empty text "
    "if it says nothing without the lost sentence."
    " Work from a job that has ended is in the past tense; present tense is only for a role that runs to Present."
)


def _restates_posting(claim: dict, text: str) -> bool:
    """About the job and not about the candidate."""
    return not _FIRST_PERSON.search(text.lower()) and any(
        i.startswith("J") for i in claim.get("ids", [])
    )


def _orphans(claims: list[dict], final: dict, fixes: dict) -> list[tuple]:
    """Letter sentences that point back at a removed one. A fix replaces the
    sentence; without one it is removed too, and its follower is looked at next."""
    lost, found = False, []
    for c in claims:
        if c["kind"] != "letter":
            continue
        text = final.get(c["slot"])
        if text and lost and _POINTS_BACK.search(text):
            found.append((c, text))
            text = final[c["slot"]] = fixes.get(c["id"])
        lost = not text
    return found


def _once(claims: list[dict], final: dict) -> list[str]:
    """Drops a letter sentence whose CV facts earlier sentences already used. The
    close may look back; a sentence with no CV bullet behind it makes no point."""
    used, dropped = set(), []
    for c in claims:
        if c["kind"] != "letter" or not final.get(c["slot"]):
            continue
        points = {i for i in c.get("ids", []) if i[0] in "EP" and "." in i}
        if points and points <= used and c["slot"][0] != "close":
            final[c["slot"]] = None
            dropped.append(c["text"])
        used |= points
    return dropped


def _rebuild(content, user: dict, final: dict):
    cv = (user.get("cv") or {}).get("structured") or {}
    out = content.model_copy(deep=True)

    def kept(kind, index, items):
        return [
            (old, final[(kind, index, i)])
            for i, old in enumerate(items)
            if final[(kind, index, i)]
        ]

    for r, role in enumerate(out.tailored_experience):
        bullets = [
            old.model_copy(update={"text": text})
            for old, text in kept("role", r, role.bullets)
        ]
        if not bullets:  # a real job is never left empty
            jobs = cv.get("experience") or []
            j = match_roles(out.tailored_experience, jobs)[r]
            real = [] if j is None else jobs[j].get("bullets") or []
            bullets = [
                role.bullets[0].model_copy(update={"text": t}) for t in real[:3]
            ] or role.bullets[:0]
        role.bullets = bullets
    out.tailored_experience = [r for r in out.tailored_experience if r.bullets]
    emptied = set()
    for p, project in enumerate(out.selected_projects):
        had = bool(project.bullets)
        project.bullets = [t for _, t in kept("project", p, project.bullets)]
        if had and not project.bullets:  # everything said about it was rejected
            emptied.add(p)
    out.selected_projects = [
        x for p, x in enumerate(out.selected_projects) if p not in emptied
    ]

    def joined(kind, original):
        parts = [final[(kind, i)] for i in range(len(_sentences(original)))]
        return " ".join(p for p in parts if p)

    out.tailored_summary = joined("summary", content.tailored_summary) or (
        cv.get("summary") or ""
        if content.tailored_summary
        else content.tailored_summary
    )
    for field in LETTER_FIELDS:
        setattr(
            out.cover_letter,
            field,
            joined(field, getattr(content.cover_letter, field)),
        )
    return out
