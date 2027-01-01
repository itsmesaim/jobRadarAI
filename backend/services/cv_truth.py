"""Compares what the model read from a CV with the text of the file (no model call).

Only flags values the text does not contain. A job the model lost, or a true value moved to
the wrong job, is not seen: dates are looked up in the whole CV, not per job."""

import re
import unicodedata

from services.keyword_coverage import skill_in_text

# Both sides are written out the same way, so "Sr." matches "Senior" and "B.Sc." matches
# "Bachelor of Science". Filler words are dropped from both.
_SAME = {
    "sr": "senior",
    "jr": "junior",
    "bsc": "bachelor science",
    "msc": "master science",
    "ba": "bachelor arts",
    "ma": "master arts",
    "beng": "bachelor engineering",
    "meng": "master engineering",
    "phd": "doctor philosophy",
    "limited": "ltd",
    "incorporated": "inc",
    "corporation": "corp",
}
_FILLER = {"of", "in", "the", "and", "hons", "honours", "honors", "degree"}
_MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
_NOW = r"present|current|now|ongoing|today|to date"


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")  # ligatures and accents
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    return re.sub(r"-[ \t]*\n\s*", "", text)  # a word broken over two lines


def _tokens(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9+#]+", _plain(text).replace(".", ""))
    return [t for w in words for t in _SAME.get(w, w).split() if t not in _FILLER]


def _written(value: str, lines: list[list[str]], words: list[str]) -> bool:
    """The value's words in a row ("NodeJS" = "Node.js"), or all within three lines."""
    want = _tokens(value)
    if not want:
        return True
    squashed = "".join(want)
    for i in range(len(words)):
        run = ""
        for word in words[i : i + len(want) + 3]:
            run += word
            if run == squashed:
                return True
    if len(squashed) <= 3:
        return False
    return any(set(want) <= set(sum(lines[i : i + 3], [])) for i in range(len(lines)))


def _date_written(value: str, text: str) -> bool:
    value = _plain(value).strip()
    if re.search(rf"\b(?:{_NOW})\b", value) and not re.search(rf"\b(?:{_NOW})\b", text):
        return False
    years = re.findall(r"(?:19|20)\d\d", value)
    for y in years:  # "2018" may be written "12/18" or "- 18"
        if y not in text and not re.search(
            rf"[-\u2013\u2014/'\u2019]\s?{y[2:]}\b", text
        ):
            return False
    month = next(
        (n for n, m in enumerate(_MONTHS, 1) if re.search(rf"\b{m}", value)), 0
    )
    numbered = re.search(
        r"\b(\d{1,2})[/.\-](?:19|20)\d\d\b|(?:19|20)\d\d[/.\-](\d{1,2})\b", value
    )
    if numbered:
        month = int(numbered[1] or numbered[2])
    if not (years and 1 <= month <= 12):
        return True
    y = years[0]
    return bool(
        re.search(
            rf"\b{_MONTHS[month - 1]}|\b0?{month}[/.\-](?:{y}|{y[2:]})\b|{y}[/.\-]0?{month}\b",
            text,
        )
    )


def unsupported(structured: dict, raw_text: str) -> list[str]:
    """One sentence for each employer, title, date, degree, skill or award not in the CV text."""
    text = _plain(raw_text)
    lines = [_tokens(line) for line in text.splitlines()]
    words = [w for line in lines for w in line]
    out = []

    def check(label, value, found=None):
        value = str(value or "").strip()
        if value and not (found or (lambda v: _written(v, lines, words)))(value):
            out.append(f'{label} "{value}" is not in the text of your CV.')

    def date(value):
        return _date_written(value, text)

    for e in structured.get("experience") or []:
        check("Employer", e.get("company"))
        check("Job title", e.get("title"))
        for key in ("start", "end"):
            check(f"Date at {e.get('company')}:", e.get(key), date)
    for e in structured.get("education") or []:
        check("Degree", e.get("degree"))
        check("School", e.get("institution"))
        for key in ("start", "end"):
            check("Education date", e.get(key), date)
    for group in structured.get("skills") or []:
        items = group.get("items") or [] if isinstance(group, dict) else [group]
        for item in items:
            check(
                "Skill",
                item,
                lambda v: (
                    skill_in_text(v, text)
                    or all(_written(p, lines, words) for p in re.split(r"[(),/]", v))
                ),
            )
    for section in structured.get("other_sections") or []:
        for item in section.get("items") or []:
            check(section.get("title") or "Item", item)
    return list(dict.fromkeys(out))
