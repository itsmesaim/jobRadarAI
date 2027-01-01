"""Cover letter v2 layout: one place that turns the structured parts into a letter,
so the pack text and the PDF always read the same.

The letter never mentions missing skills or experience. Gaps live in `gaps_named`, which is a
private "gaps and prep" list for the candidate: shown only inside the app, never printed in
the letter or the PDF.
"""

from __future__ import annotations

import re

# The one length rule, in every prompt that writes a letter.
LENGTH_RULE = (
    "Aim for 180 to 250 words in the whole letter, but stop when the facts run out: a "
    "short honest letter is right, a padded one is wrong."
)

# Words a sentence cannot end on. With a full stop only the surest ones count.
_OPEN_END = re.compile(
    r"\b(?:and|or|but|the|an?|my|your|our|their|its|including|such as|because|"
    r"(?:it|the (?:role|post|posting|job)) also \w+)$",
    re.I,
)
_OPEN_END_BARE = re.compile(
    r"[,;:(\-]$|\b(?:how|that|which|who|where|when|while|with|to|of|for|in|on|at|by|from|"
    r"as|is|are|was|were|has|have|had|can|could|will|would|should)$",
    re.I,
)


def finished(text: str) -> str:
    """The text without a last sentence that breaks off. A whole sentence that only lacks
    its full stop gets one."""
    parts = re.split(r"(?<=[.!?])\s+", (text or "").strip())
    last = parts[-1]
    if not last:
        return ""
    ended = re.search(r"[.!?][\"')\]\u201d\u2019]*$", last)
    words = last[: ended.start()] if ended else last
    if _OPEN_END.search(words) or (not ended and _OPEN_END_BARE.search(words)):
        return " ".join(parts[:-1])
    return " ".join(parts) + ("" if ended else ".")


# Parts of the letter that offer the candidate's work, so only the target company fits.
OFFER_FIELDS = ("why_this_job", "close")
_LEGAL = re.compile(
    r"[\s,]+(?:ltd|limited|inc|llc|plc|gmbh|corp|corporation|co|dac)\.?$", re.I
)
_NO_COMPANY = {"freelance", "freelancer", "self-employed", "self employed", "various"}
_SOON = (
    r"(?:would|will|could|can|'d|'ll|(?:want|hope|glad|happy|keen|like|love|excited|eager"
    r"|ready|pleased) to|look(?:ing)? forward to)(?: also| then)?"
)
# An unknown name ends the phrase: "to Google.", not "help European customers".
_ENDS = r"(?=\s*(?:[.,;:!?]|$)|\s+(?:and|as|with|in|by|on|from|when|if)\b)"


def _offer(name: str, known_company: bool) -> re.Pattern:
    """What looks like an offer of future work to `name`. What the candidate did there ("my work for
    Acme", "the tests I built at Acme") is not one."""
    team = r"(?:\s+(?:team|teams))?" if known_company else ""
    ends = r"\b" if known_company else _ENDS
    tail = rf"(?:your |the )?({name}){team}{ends}"
    ways = [
        rf"(?:join|help|support)(?:ing)? {tail}",
        rf"(?:work|start)(?:ing)? (?:at|for{'|with' if known_company else ''}) {tail}",
        rf"(?:bring|offer|apply|contribute|add)(?:ing)?\b(?:(?!\bI\b)[^.;!?])*?(?<!ed) to {tail}",
    ]
    yours = rf"|\byour (?:{name})\s+(?:team|teams)\b" if known_company else ""
    return re.compile(rf"{_SOON} (?:{'|'.join(ways)}){yours}")


_TO_A_NAME = _offer(r"[A-Z][\w&.-]*[\w&]", known_company=False)


def _offered_employers(text: str, *, employers, company: str, posting: str) -> list:
    """Past employers this text offers work to. One the post itself names is fine."""
    allowed = f"{company}\n{posting}"
    found = []
    for employer in employers:
        name = _LEGAL.sub("", (employer or "").strip())
        if not name or name.lower() in _NO_COMPANY or name.lower() in allowed.lower():
            continue
        if _offer(re.escape(name), known_company=True).search(text or ""):
            found.append(name)
    return found


def other_companies(
    text: str, *, employers: list[str], company: str, posting: str, known: str
) -> list[str]:
    """Names this text offers work to that are not the company applied to: a past employer,
    or a name that neither the CV nor the post has (which may also be a person)."""
    found = _offered_employers(
        text, employers=employers, company=company, posting=posting
    )
    for m in _TO_A_NAME.finditer(text or ""):
        name = m[m.lastindex]
        if name.lower() not in f"{company}\n{posting}\n{known}".lower():
            found.append(name)
    return list(dict.fromkeys(found))


def suspected_offers(
    cl, *, employers: list[str], company: str, posting: str, known: str
) -> list[tuple[str, str]]:
    """(sentence, company) for each sentence of the letter that may offer the candidate's
    work to another company. The code cannot be sure, so it only reports them."""
    return [
        (sentence, ", ".join(names))
        for field in OFFER_FIELDS
        for sentence in re.split(r"(?<=[.!?])\s+", (getattr(cl, field) or "").strip())
        if (
            names := other_companies(
                sentence,
                employers=employers,
                company=company,
                posting=posting,
                known=known,
            )
        )
    ]


def paragraphs(cl) -> list[str]:
    """Two paragraphs: proof, then why this job plus the close. No gap statements."""
    why = getattr(cl, "why_this_job", "")
    groups = [
        [cl.strongest_match, cl.concrete_example],
        [why, cl.close],
    ]
    out = [" ".join(t for p in g if (t := finished(p))) for g in groups]
    return [p for p in out if p]


def gaps_and_prep(cl) -> list[str]:
    """The candidate's private notes: what the job wants that the CV does not show, and how to prepare."""
    return [
        g.strip() for g in (getattr(cl, "gaps_named", None) or []) if g and g.strip()
    ]


def render(cl, *, name: str, company: str = "") -> str:
    body = "\n\n".join(paragraphs(cl))
    return f"Dear Hiring Team,\n\n{body}\n\nBest regards,\n{name}\n"
