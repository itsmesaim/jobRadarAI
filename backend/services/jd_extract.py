"""
Pull title / company / location / salary / visa hints out of a pasted job page.

Rules run first and cost nothing. The LLM is only asked for title/company when
the rules could not find them (see llm_title_company), so most pastes never
spend a token.

Self-check: `python -m services.jd_extract`
"""

import re

from langchain_core.messages import HumanMessage, SystemMessage

from config import settings
from services.ai_models import env_llm
from services.ai_usage import record_from_llm_response
from services.jd_text import fit_jd
from services.llm import get_llm, json_object, text_of
from services.prompt_safety import fence

_DASH = chr(0x2013) + chr(
    0x2014
)  # en/em dash, built from code points so the source stays plain

# Page chrome and badges that show up before the real title when a page is copied whole.
_NOISE = re.compile(
    r"^(skip to|sign in|log in|apply|save|share|report|back|home|menu|jobs?|search|"
    r"easy apply|promoted|actively (hiring|recruiting)|\d+ (applicants?|clicks?)|"
    r"full[- ]time|part[- ]time|contract|remote|hybrid|on-?site|new|posted)\b",
    re.I,
)
_LABELS = {
    "title": re.compile(
        r"^[^\S\n]*(?:job\s*title|position|role)\s*[:\-]\s*(.{3,100})$", re.I | re.M
    ),
    "company": re.compile(
        r"^[^\S\n]*(?:company(?:\s*name)?|employer|hiring\s*organi[sz]ation)\s*[:\-]\s*(.{2,80})$",
        re.I | re.M,
    ),
    "location": re.compile(
        r"^[^\S\n]*(?:work\s*)?location\s*[:\-]\s*(.{2,80})$", re.I | re.M
    ),
}
_ABOUT = re.compile(
    r"^[^\S\n]*(?i:about|join)\s{1,20}([A-Z][\w&.'\- ]{1,60}?)[^\S\n]*$", re.M
)
_IS_A = re.compile(
    r"\b([A-Z][\w&.'\-]{1,40}(?: [A-Z][\w&.'\-]{1,40}){0,3}) (?:is|are) "
    r"(?:a|an|the|looking|hiring|seeking|one of)\b"
)
# "Acme is a leading payments company": the post itself says who is hiring. A name written
# small ("malomatia") counts at the start of a sentence.
_STATED = re.compile(
    r"(?:\b([A-Z][\w&.'\-]{1,40}(?: [A-Z][\w&.'\-]{1,40}){0,3})|"
    r"(?:^|(?<=[.!?] ))([a-z][\w&\-]{2,40})) is (?:a|an|the|one of)\b"
    r"[^.!?\n]{0,120}?\b(?:company|companies|provider|firm|start-?up|scale-?up|agency|"
    r"consultancy|organi[sz]ation|business|bank|manufacturer|retailer|employer)\b",
    re.M,
)
# First words of a sentence that look like a company in "<Word> is a ..." but are not one.
_NOT_COMPANY = {
    "we",
    "they",
    "you",
    "it",
    "this",
    "that",
    "there",
    "our",
    "your",
    "their",
    "he",
    "she",
    "i",
    "the",
    "a",
    "an",
    "who",
    "what",
    "which",
    "someone",
    "everyone",
    "role",
    "job",
    "position",
    "team",
    "candidate",
    "ideal",
    "successful",
    "ours",
    "client",
    "here",
}
_ROLE_WORD = re.compile(
    r"\b(engineer|developer|analyst|manager|designer|scientist|lead|architect|specialist|"
    r"consultant|officer|director|administrator|technician|assistant|coordinator|executive|"
    r"intern|writer|marketer|recruiter|accountant|programmer|tester|researcher|advisor|"
    r"representative|associate|head|principal|devops|sre)\b",
    re.I,
)
_WORKPLACE = re.compile(
    r"^(remote|hybrid|on-?site|full[- ]time|part[- ]time|contract|permanent|temporary|"
    r"\d+\s*(?:days?|years?)|\(.*\))",
    re.I,
)
_TEAM_WORD = re.compile(
    r"\b(team|teams|group|department|division|squad|platform|infrastructure|engineering|"
    r"product|growth|operations|security|data|backend|frontend)\b",
    re.I,
)
_HEAD_SEP = re.compile(rf"\s*,\s*|\s+[-{_DASH}]\s+")
_TITLE_AT = re.compile(r"^(.{3,100}?)\s+(?:at|@|\|)\s+([A-Z][^|]{1,60})")

_CUR = r"(?:[€£$₹]|USD|EUR|GBP|INR|AED|CAD|AUD)"
_NUM = r"\d[\d,.]*\s?[kKmM]?"
_SALARY = re.compile(
    rf"{_CUR}\s?{_NUM}(?:\s?(?:-|to|[{_DASH}])\s?{_CUR}?\s?{_NUM})?"
    r"(?:\s?(?:per|/|a)\s?(?:year|yr|annum|month|hour|hr|day|week))?",
    re.I,
)

_NO_SPONSOR = re.compile(
    r"no (?:visa )?sponsorship|unable to sponsor|cannot sponsor|"
    r"not (?:able|in a position) to sponsor|"
    r"must (?:already )?(?:have|hold) (?:the )?(?:right|authori[sz]ation) to work|"
    r"must be (?:legally )?(?:authori[sz]ed|eligible) to work|"
    r"(?:u\.?s\.?|uk|eu) citizens? only|security clearance",
    re.I,
)
_SPONSOR = re.compile(
    r"visa sponsorship (?:is )?(?:available|provided|offered)|we (?:can |will )?sponsor|"
    r"sponsorship (?:is )?available|relocation (?:support|package|assistance)",
    re.I,
)


_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_CAPS = {"title": 100, "company": 80, "location": 80, "salary_text": 60}


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", _CTRL.sub("", s)).strip(" \t-:|,")


def _cap(d: dict) -> dict:
    """Extracted values are shown in the UI and stored: keep them short plain text."""
    return {k: (v[: _CAPS[k]] if k in _CAPS else v) for k, v in d.items()}


def _split_headline(line: str) -> tuple[str, str, str]:
    """'Backend Developer, Northwind Billing, Dublin (hybrid)' -> title, company, location.
    Only when the first part names a role, the second does not, and there is no other cue.
    """
    parts = [_clean(p) for p in _HEAD_SEP.split(line)]
    parts = [p for p in parts if p]
    if len(parts) < 2 or len(parts) > 4:
        return line, "", ""
    head, second = parts[0], parts[1]
    if not _ROLE_WORD.search(head) or len(head.split()) > 8:
        return line, "", ""
    if _WORKPLACE.match(second):
        return head, "", ""  # "Product Designer, Remote": the rest is not a company
    if (
        _ROLE_WORD.search(second)
        or _TEAM_WORD.search(second)
        or len(second.split()) > 5
    ):
        return line, "", ""  # "Senior Engineer, Platform Team" style: leave it whole
    loc = _clean(re.sub(r"\(.*?\)", "", parts[2])) if len(parts) > 2 else ""
    return head, second, loc


def _stated_company(text: str) -> str:
    for m in _STATED.finditer(text):
        name = _clean(m[1] or m[2])
        if name.split()[0].lower() not in _NOT_COMPANY:
            return name
    return ""


def posting_company(job: dict) -> str:
    """The company a letter is for. The saved one, unless the post never names it and says
    plainly that another company is hiring."""
    saved = str(job.get("company") or "").strip()
    # a linked page is not guessed from by its lines: see url_fetch._job_page
    text = job.get("guess_text") or job.get("full_text") or ""
    plain = lambda s: re.sub(r"[\W_]+", "", s).lower()
    if saved and plain(saved) in plain(text):
        return saved
    label = _LABELS["company"].search(text)
    named = _clean(label[1]) if label else _stated_company(text)
    if not named or (saved and plain(named) in plain(saved)):
        return saved
    return named[: _CAPS["company"]]


def _title_and_company(text: str) -> tuple[str, str]:
    title, company, _ = _title_company_location(text)
    return title, company


def _title_company_location(text: str) -> tuple[str, str, str]:
    title = company = headline_loc = ""
    if m := _LABELS["title"].search(text):
        title = _clean(m.group(1))
    if m := _LABELS["company"].search(text):
        company = _clean(m.group(1))
    if not title:
        for line in text.splitlines()[:15]:
            line = _clean(line)
            if (
                3 <= len(line) <= 100
                and len(line.split()) <= 12
                and not _NOISE.match(line)
            ):
                title = line
                break
    if title and not company and (m := _TITLE_AT.match(title)):
        title, company = _clean(m.group(1)), _clean(m.group(2))
    if title and not company:
        title, company, headline_loc = _split_headline(title)
    if not company:
        company = _stated_company(text)
    if not company:
        for m in (_ABOUT.search(text), _IS_A.search(text)):
            if m and _clean(m.group(1)).split()[0].lower() not in _NOT_COMPANY:
                company = _clean(m.group(1))
                break
    return title, company, headline_loc


def extract_fields(text: str) -> dict:
    """Rule-based pass. Empty string means "not found", never a guess."""
    text = text or ""
    title, company, headline_loc = _title_company_location(text)
    loc = _LABELS["location"].search(text)
    salary = next(
        (m.group(0).strip() for m in _SALARY.finditer(text) if len(m.group(0)) >= 5), ""
    )
    no_sponsor, sponsor = bool(_NO_SPONSOR.search(text)), bool(_SPONSOR.search(text))
    visa = "" if no_sponsor == sponsor else ("not_offered" if no_sponsor else "offered")
    return _cap(
        {
            "title": title,
            "company": company,
            "location": _clean(loc.group(1)) if loc else headline_loc,
            "salary_text": salary,
            "visa": visa,
            "source": "rules",
        }
    )


_LLM_PROMPT = (
    "Read the job posting and return ONLY a JSON object "
    '{"title": "", "company": "", "location": ""}. Use an empty string for anything '
    "the text does not state. Copy its words, never translate or guess. No markdown, no commentary."
)


def _words_in(value: str, text: str) -> bool:
    """These words, in this order, are in the text."""
    want, have = (" ".join(re.findall(r"\w+", s.casefold())) for s in (value, text))
    return bool(want) and f" {want} " in f" {have} "


async def llm_title_company(text: str, user_id: str) -> dict:
    """One small LLM call for what the rules missed. Any failure returns {}."""
    try:
        llm = await env_llm(get_llm)
        response = await llm.ainvoke(
            [
                SystemMessage(content=_LLM_PROMPT),
                HumanMessage(content=fence("job posting", fit_jd(text))),
            ]
        )
        data = json_object(text_of(response))
    except Exception:
        return {}
    model = getattr(llm, "model", getattr(llm, "model_name", settings.openai_model))
    await record_from_llm_response(
        user_id,
        response,
        operation="jd_extract",
        provider=settings.llm_provider,
        model=str(model or "unknown"),
    )

    def said(key: str) -> str:
        """The value, when the post has those words."""
        value = data.get(key) or ""
        value = value[0] if isinstance(value, list) and value else value
        value = _clean(str(value))
        # "Cork, Ireland" for a post that only says Cork: the part it says
        parts = value.split(",") if key == "location" else [value]
        return ", ".join(_clean(p) for p in parts if _words_in(p, text))

    return _cap({k: said(k) for k in ("title", "company", "location")})


if __name__ == "__main__":
    a = extract_fields(
        "Skip to content\nFull Stack Engineer at Licorne Society\nParis, France\n"
        "Salary: €45,000 - €60,000 per year\nWe are unable to sponsor visas."
    )
    assert a["title"] == "Full Stack Engineer" and a["company"] == "Licorne Society", a
    assert a["salary_text"].startswith("€45,000") and a["visa"] == "not_offered", a

    b = extract_fields(
        "Job title: Backend Dev\nCompany: Acme Ltd\nLocation: Dublin\nWe sponsor visas."
    )
    assert (b["title"], b["company"], b["location"], b["visa"]) == (
        "Backend Dev",
        "Acme Ltd",
        "Dublin",
        "offered",
    ), b

    c = extract_fields(
        "Apply\nSave\nData Engineer\nAbout Northwind Labs\nNo pay listed."
    )
    assert (c["title"], c["company"], c["salary_text"]) == (
        "Data Engineer",
        "Northwind Labs",
        "",
    ), c

    d = extract_fields("Remote\nhello")
    assert d["company"] == "", d  # nothing to find: caller falls back to the LLM
    print("jd_extract ok")
