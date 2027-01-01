"""LaTeX CV boilerplate for apply-pack copy-paste workflows."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from urllib.parse import urlparse

from services.roles import originals_for
from services.markets import work_market
from services import keyword_coverage

# Geometry skins for cv_template_preset (slate | classic | compact | technical).
# "slate" is the default and has its own template (CV_LATEX_SLATE), geometry included.
_TEMPLATE_GEOMETRY = {
    "slate": "",
    "classic": r"\usepackage[a4paper, top=1.1cm, bottom=1.1cm, left=1.35cm, right=1.35cm]{geometry}",
    "compact": r"\usepackage[a4paper, top=0.85cm, bottom=0.85cm, left=1.1cm, right=1.1cm]{geometry}",
    "technical": r"\usepackage[a4paper, top=1.0cm, bottom=1.0cm, left=1.2cm, right=1.2cm]{geometry}",
}
_TEMPLATE_TITLE_SPACING = {
    "slate": "",
    "classic": r"\titlespacing{\section}{0pt}{6pt}{4pt}",
    "compact": r"\titlespacing{\section}{0pt}{4pt}{2pt}",
    "technical": r"\titlespacing{\section}{0pt}{5pt}{3pt}",
}
DEFAULT_PRESET = "slate"
_DEFAULT_SECTIONS = (
    "summary",
    "skills",
    "experience",
    "projects",
    "education",
    "certifications",
    "languages",
    "other_sections",
)
_SECTION_TITLES = {
    "summary": "Summary",
    "skills": "Technical Skills",
    "experience": "Professional Experience",
    "projects": "Key Projects",
    "education": "Education",
    "certifications": "Certifications",
    "languages": "Languages",
    "other_sections": "Additional Information",
}
_SECTION_PLACEHOLDERS = {
    "summary": "{{{SUMMARY_PLACEHOLDER}}}",
    "skills": "{{{SKILLS_PLACEHOLDER}}}",
    "experience": "{{{EXPERIENCE_PLACEHOLDER}}}",
    "projects": "{{{PROJECTS_PLACEHOLDER}}}",
    "education": "{{{EDUCATION_PLACEHOLDER}}}",
    "certifications": "{{{CERTIFICATIONS_PLACEHOLDER}}}",
    "languages": "{{{LANGUAGES_PLACEHOLDER}}}",
    "other_sections": "{{{OTHER_SECTIONS_PLACEHOLDER}}}",
}

# Default structure, external LLM tailors body sections from MASTER CV; keep preamble intact.
# {{{GEOMETRY}}} / {{{TITLE_SPACING}}} / {{{BODY_SECTIONS}}} filled by _boilerplate_for_user.
CV_LATEX_SLATE = r"""\documentclass[10pt, a4paper]{article}
\usepackage[a4paper, top=10.3mm, bottom=16mm, left=16mm, right=16mm]{geometry}
\usepackage{enumitem}
\usepackage{titlesec}
\usepackage{xcolor}
\definecolor{accent}{HTML}{2C4A5E}
\definecolor{ink}{HTML}{1B1B1B}
\usepackage{hyperref}
\usepackage{fontspec}
\IfFontExistsTF{Latin Modern Sans}{\setmainfont{Latin Modern Sans}[Ligatures={NoCommon,NoDiscretionary}]}{\setmainfont{DejaVu Sans}[Ligatures={NoCommon,NoDiscretionary}]}
\usepackage{microtype}
\clubpenalty=10000
\widowpenalty=10000
\setlength{\parindent}{0pt}
\setlength{\parskip}{0pt}

\hypersetup{colorlinks=true, urlcolor=accent, linkcolor=accent}

\titleformat{\section}{\bfseries\color{accent}}{}{0em}{}[{\color{accent}\titlerule[0.4pt]}]
\titlespacing{\section}{0pt}{8pt}{3pt}

\pagestyle{empty}

\setlist[itemize]{leftmargin=0.9em, topsep=1pt, itemsep=0.5pt, parsep=0pt, partopsep=0pt}
\renewcommand{\labelitemi}{\tiny\textbullet}

\AtBeginDocument{\color{ink}}

\begin{document}

{\LARGE\bfseries\color{accent} NAME_PLACEHOLDER\par}
\vspace{2pt}
{\small {{{CONTACT_LINE}}}\par}
{\small {{{LINKS_LINE}}}\par}

{{{BODY_SECTIONS}}}

\end{document}
"""

CV_LATEX_BOILERPLATE = r"""\documentclass[10pt, a4paper]{article}
{{{GEOMETRY}}}
\usepackage{enumitem}
\usepackage{titlesec}
\usepackage{hyperref}
\usepackage{fontspec}
\IfFontExistsTF{Latin Modern Roman}{\setmainfont{Latin Modern Roman}[Ligatures={NoCommon,NoDiscretionary}]}{\setmainfont{DejaVu Serif}[Ligatures={NoCommon,NoDiscretionary}]}
\usepackage{microtype}
\clubpenalty=10000
\widowpenalty=10000
\usepackage{parskip}
\usepackage{xcolor}

\hypersetup{colorlinks=true, urlcolor=black, linkcolor=black}

\titleformat{\section}{\bfseries\normalsize}{}{0em}{}[\titlerule]
{{{TITLE_SPACING}}}

\pagestyle{empty}

\setlist[itemize]{leftmargin=1.4em, topsep=2pt, itemsep=1pt, parsep=0pt}
\renewcommand{\labelitemi}{\tiny\textbullet}

\begin{document}

\begin{center}
  {\LARGE \textbf{NAME_PLACEHOLDER}}\\[4pt]
  {{{CONTACT_LINE}}}\\[2pt]
  {{{LINKS_LINE}}}
\end{center}

\vspace{-2pt}

{{{BODY_SECTIONS}}}

\end{document}
"""


def _normalize_template_prefs(user: dict) -> tuple[str, list[str]]:
    """Return (preset, ordered visible section keys)."""
    preset = (user.get("cv_template_preset") or DEFAULT_PRESET).strip().lower()
    if preset not in _TEMPLATE_GEOMETRY:
        preset = DEFAULT_PRESET
    raw = user.get("cv_sections") or {}
    # Technical defaults to skills-forward unless user set an order.
    if preset == "technical":
        order = ["skills", *(s for s in _DEFAULT_SECTIONS if s != "skills")]
    else:
        order = list(_DEFAULT_SECTIONS)
    if isinstance(raw, dict) and isinstance(raw.get("order"), list) and raw["order"]:
        cleaned = [
            s for s in raw["order"] if isinstance(s, str) and s in _SECTION_TITLES
        ]
        for s in _DEFAULT_SECTIONS:
            if s not in cleaned:
                cleaned.append(s)
        order = cleaned
    visible = []
    for key in order:
        if isinstance(raw, dict) and key in raw and raw[key] is False:
            continue
        visible.append(key)
    if not visible:
        visible = list(_DEFAULT_SECTIONS)
    return preset, visible


def _is_slate(user: dict) -> bool:
    """True when the built-in slate template is what will render (not a custom upload)."""
    if (user.get("cv_latex_template") or "").strip():
        return False
    return _normalize_template_prefs(user)[0] == "slate"


_GAP = "\n\\vspace{3pt}\n"  # between entries, slate only


_EMPTY_ITEM_RE = re.compile(r"^[ \t]*\\item[ \t]*$\n?", re.M)


def _strip_empty_items(tex: str) -> str:
    return _EMPTY_LIST_RE.sub("", _EMPTY_ITEM_RE.sub("", tex))


# LaTeX rejects a list with nothing in it ("perhaps a missing \\item").
_EMPTY_LIST_RE = re.compile(r"\\begin\{itemize\}\s*\\end\{itemize\}\n?")


def _fill(tex: str, replacements: dict[str, str]) -> str:
    """Put the values in. An empty header value takes its line break with it: "\\\\" on an
    empty line stops the compile with "There's no line here to end"."""
    for key in ("{{{CONTACT_LINE}}}", "{{{LINKS_LINE}}}"):
        if key in replacements and not replacements[key]:
            tex = re.sub(re.escape(key) + r"[ \t]*\\\\(\[[^\]]*\])?[ \t]*\n?", "", tex)
    for key, val in replacements.items():
        tex = tex.replace(key, val)
    return tex


# A heading followed only by blank lines or % comments before the next
# heading (or the end) printed as an empty "Key Projects" on the PDF.
_EMPTY_SECTION_RE = re.compile(
    r"\\section\{[^}]*\}\s*(?:%[^\n]*\s*)*(?=\\section\{|\\end\{document\})"
)


def _drop_empty_sections(tex: str) -> str:
    return _EMPTY_SECTION_RE.sub("", tex)


def custom_template_error(user: dict) -> str | None:
    """Why the saved custom template is not being used, or None."""
    custom = (user.get("cv_latex_template") or "").strip()
    if not custom:
        return None
    from services.latex_template_safe import sanitize_and_validate_latex

    try:
        sanitize_and_validate_latex(custom)
    except ValueError as exc:
        return str(exc)
    return None


def _boilerplate_for_user(user: dict) -> str:
    custom = (user.get("cv_latex_template") or "").strip()
    if custom:
        # User-uploaded .tex. Re-validated here, not only on save, so templates
        # stored before a validator fix can't reach the compiler. Placeholders
        # are filled in personalize_boilerplate.
        from services.latex_template_safe import sanitize_and_validate_latex

        try:
            from services.pdf_compile import CUSTOM_MARKER

            return CUSTOM_MARKER + sanitize_and_validate_latex(custom)
        except ValueError:
            pass  # fall through to the built-in template

    preset, sections = _normalize_template_prefs(user)
    body_parts = []
    for key in sections:
        title = _SECTION_TITLES[key]
        ph = _SECTION_PLACEHOLDERS[key]
        body_parts.append(f"\\section{{{title}}}\n\n{ph}\n")
    tex = CV_LATEX_SLATE if preset == "slate" else CV_LATEX_BOILERPLATE
    tex = tex.replace("{{{GEOMETRY}}}", _TEMPLATE_GEOMETRY[preset])
    tex = tex.replace("{{{TITLE_SPACING}}}", _TEMPLATE_TITLE_SPACING[preset])
    tex = tex.replace("{{{BODY_SECTIONS}}}", "\n".join(body_parts))
    return tex


def _de_emdash(text: str) -> str:
    """Em dashes read as AI-generated to a lot of hiring managers. Comma or hyphen."""
    if not text:
        return text
    text = re.sub(r"\s*\u2014\s*", ", ", text)
    return text.replace("\u2014", "-")


_LATEX_SPECIALS = {
    "\\": r"\textbackslash{}",
    "%": r"\%",
    "&": r"\&",
    "#": r"\#",
    "_": r"\_",
    "{": r"\{",
    "}": r"\}",
    "$": r"\$",
    # ^^5c is TeX's input-level spelling of a backslash: unescaped, CV/LLM text
    # like ^^5cinput^^7b/etc/x^^7d reads server files into the PDF.
    "^": r"\textasciicircum{}",
    "~": r"\textasciitilde{}",
    # \item [x] and \\[x] read a bracket as an option, not as text.
    "[": "{[}",
}
_LATEX_SPECIALS_RE = re.compile("|".join(re.escape(c) for c in _LATEX_SPECIALS))


def _latex_escape(text) -> str:
    if text is None or text == "":
        return ""
    text = str(text)  # parsed CV JSON can hold numbers (year 2021, grade 3.8)
    # Single pass, so the braces of an inserted \textbackslash{} are not escaped again.
    return _LATEX_SPECIALS_RE.sub(
        lambda m: _LATEX_SPECIALS[m.group()], _de_emdash(text)
    )


# A dot or comma between digits ("99.9%", "1,200") does not end the clause.
_MEASURED_BY_RE = re.compile(
    r",?\s*(?:as measured by|measured by)\s+(?:[^,.;]|(?<=\d)[.,](?=\d))+",
    re.IGNORECASE,
)


def _same_line(text: str) -> str:
    return " ".join(_de_emdash(text).split()).rstrip(".").lower()


def _clean_bullet(b, cv_lines=()) -> str:
    """Strips any measured-by clause from a TailoredBullet (services.apply_pack) that
    isn't backed by a real MASTER CV metric, regardless of what the bullet text claims.
    `cv_lines`: that job's own CV bullets. A bullet that is one of them is never cut.
    """
    if b.has_real_metric or _same_line(b.text) in map(_same_line, cv_lines):
        return b.text
    return _MEASURED_BY_RE.sub("", b.text).strip()


_SAFE_URL_RE = re.compile(
    r"^https?://[A-Za-z0-9](?:[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]*)$"
)


def _safe_url(url: str | None) -> str | None:
    """CV-extracted URLs are untrusted text ending up inside a LaTeX \\href{} target, an
    argument hyperref doesn't reliably catcode-escape the way body text does. Reject
    anything that isn't a clean http(s) URL rather than trust LLM/CV-controlled input,
    a malformed or adversarial string here could break compilation or inject LaTeX.
    CVs usually list bare domains ("example.com", not "https://example.com"), so a
    missing scheme is normalized in before validating, it isn't treated as malformed."""
    if not url:
        return None
    url = url.strip()
    if not re.match(r"^https?://", url, re.IGNORECASE):
        if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", url):
            return None  # some other scheme (javascript:, data:, mailto:, ...), reject outright
        url = f"https://{url}"
    if len(url) > 300 or not _SAFE_URL_RE.match(url):
        return None
    return url


def _href(url: str, label: str) -> str:
    """A link for a _safe_url address. # and % are escaped: a bare one breaks the compile
    when the link sits inside another command (Slate's italic link line)."""
    return f"\\href{{{url.replace('%', chr(92) + '%').replace('#', chr(92) + '#')}}}{{{label}}}"


def _slug_part(text: str, max_len: int = 24) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "_", (text or "").strip())
    s = s.strip("_")
    return (s[:max_len] or "Role").rstrip("_")


_PLACEHOLDER_NAMES = {"company", "role", "unknown", "none", "n_a", "na"}


def _real_part(text, max_len: int) -> str:
    """The slug, or "" when there is nothing real to name (never a placeholder word)."""
    slug = re.sub(r"[^A-Za-z0-9]+", "_", str(text or "").strip()).strip("_")[:max_len]
    slug = slug.rstrip("_")
    return "" if slug.lower() in _PLACEHOLDER_NAMES else slug


def _filename_parts(user: dict, job: dict) -> tuple[str, str, str]:
    structured = (user.get("cv") or {}).get("structured") or {}
    words = (structured.get("name") or user.get("name") or "Candidate").split()
    name_part = _slug_part(
        "_".join(words[:1] + words[-1:] if len(words) > 1 else words), 30
    )
    return (
        name_part,
        _real_part(job.get("company"), 20),
        _real_part(job.get("title"), 40),
    )


def suggested_tex_filename(user: dict, job: dict) -> str:
    """First_Last_Company_Role.tex; a missing company or role is left out, never faked."""
    name, company, role = _filename_parts(user, job)
    return "_".join(p for p in (name, company, role) if p) + ".tex"


def suggested_pdf_filename(user: dict, job: dict, suffix: str = "") -> str:
    """Same stem as the .tex name, plus optional suffix. A cover letter for a job with no
    company is named First_Last_Role_CoverLetter.pdf."""
    name, company, role = _filename_parts(user, job)
    if suffix == "cover_letter" and not company:
        suffix = "CoverLetter"
    tail = f"_{suffix}" if suffix else ""
    return "_".join(p for p in (name, company, role) if p) + f"{tail}.pdf"


def _display_url(url: str, *, host_only: bool = False) -> str:
    """Visible link text: hostname, or host/path for GitHub repos and project demos."""
    parsed = urlparse(url)
    host = (parsed.netloc or "").removeprefix("www.")
    path = parsed.path or ""
    if parsed.fragment:  # "site.dev/#/project" is the project, not the home page
        path += f"#{parsed.fragment}"
    path = path.rstrip("/")
    if host_only or not path:
        return host or url
    return f"{host}{path}"


# A bare "|" becomes an em dash under microtype; \textbar{} is safe.
_SEP = " \\textbar{} "


def _contact_line(user: dict) -> str:
    """City/phone/email from the CV they uploaded, not from job-search locations."""
    structured = (user.get("cv") or {}).get("structured") or {}
    parts = []
    loc = (structured.get("location") or "").strip()
    if loc:
        parts.append(_latex_escape(loc))
    phone = (structured.get("phone") or "").strip()
    if phone:
        parts.append(_latex_escape(phone))
    email = (structured.get("email") or "").strip()
    if email:
        parts.append(
            f"\\href{{mailto:{_latex_escape(email)}}}{{{_latex_escape(email)}}}"
        )
    return _SEP.join(parts)


LINK_KEYS = ("website", "linkedin", "github")


def clean_link(value: str | None) -> str:
    """A usable web address, or "". A bare word passes as a host name, so require a dot."""
    url = _safe_url(value)
    return url if url and "." in url.split("/")[2] else ""


def cv_links(user: dict) -> dict[str, str]:
    """Links as the CV parse gave them, cleaned. Unusable ones are empty."""
    from services.cv_parser import links_by_kind  # late: it loads the PDF readers

    found = ((user.get("cv") or {}).get("structured") or {}).get("links")
    found = links_by_kind(found)
    return {key: clean_link(found.get(key)) for key in LINK_KEYS}


def links_of(user: dict) -> dict[str, str]:
    """What gets printed: the user's edit where there is one ("" hides it), else the CV."""
    return {**cv_links(user), **(user.get("links") or {})}


def _header_links_line(user: dict, job: dict | None = None) -> str:
    """Second header line from THIS user's links + visa/location, not a fixed Ireland line."""
    links = links_of(user)
    parts = []
    website = _safe_url(links.get("website"))
    if website:
        label = _latex_escape(_display_url(website, host_only=True))
        parts.append(_href(website, label))
    linkedin = _safe_url(links.get("linkedin"))
    if linkedin:
        parts.append(_href(linkedin, "LinkedIn"))
    github = _safe_url(links.get("github"))
    if github:
        parts.append(_href(github, "GitHub"))
    auth = _work_auth_line(user, job)
    if auth:
        parts.append(auth)
    if not parts:
        return ""
    return _SEP.join(parts)


def _work_auth_line(user: dict, job: dict | None = None) -> str:
    """Built only from what the user explicitly declared in Settings
    (nationality, visa_country, visa_type) - never guessed from the CV's
    free-text location, which conflates city and country."""
    if user.get("markets") is None:  # saved before country cards
        country = (user.get("visa_country") or "").strip()
        visa_type = (user.get("visa_type") or "").strip()
    else:
        card = work_market(user, job) or {}
        answer = card.get("sponsorship")
        visa_type = card.get("visa_type") or ""
        # Never claim eligibility the user did not state for this country.
        claim = answer == "not_needed" or (visa_type and answer != "needed")
        country = card.get("country", "") if claim else ""
        visa_type = visa_type if claim else ""

    lead = ""  # hard rule: never put nationality in the CV header
    if country and visa_type:
        elig = f"eligible to work in {country} ({visa_type})"
    elif country:
        elig = f"eligible to work in {country}"
    elif visa_type:
        elig = visa_type
    else:
        elig = ""

    line = " - ".join(p for p in (lead, elig) if p)
    return _latex_escape(line[:1].upper() + line[1:]) if line else ""


_CATEGORY_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _closest_real_category(
    produced: str, real_categories: dict[str, str]
) -> str | None:
    """Deterministic backstop for when the LLM names a category that's close but not
    an exact match ("Cloud Technologies" vs the real "Cloud & DevOps"), remaps to the
    best token-overlap real category instead of silently dropping the whole group,
    same reasoning as the prompt-only-doesn't-hold pattern used elsewhere in rating.
    """
    produced_tokens = set(_CATEGORY_TOKEN_RE.findall(produced.lower()))
    if not produced_tokens:
        return None
    best_name, best_overlap = None, 0
    for real_lower, real_name in real_categories.items():
        overlap = len(produced_tokens & set(_CATEGORY_TOKEN_RE.findall(real_lower)))
        if overlap > best_overlap:
            best_name, best_overlap = real_name, overlap
    return best_name


def _render_skills(skills_data: list, paragraphs: bool = False) -> str:
    if not skills_data:
        return "% Add skills from MASTER CV"
    if isinstance(skills_data[0], dict):
        lines = [
            f"\\textbf{{{_latex_escape(g.get('category', 'Other'))}:}} "
            + ", ".join(_latex_escape(s) for s in g.get("items", []))
            for g in skills_data
            if g.get("items")
        ]
        sep = "\n\n" if paragraphs else "\\\\\n"  # slate: one paragraph per category
        return sep.join(lines) if lines else "% Add skills from MASTER CV"
    # Legacy flat-list shape, CVs parsed before categorization was added.
    return (
        "\\begin{itemize}\n  \\item "
        + ", ".join(_latex_escape(s) for s in skills_data)
        + "\n\\end{itemize}"
    )


def _project_links_line(p: dict) -> str:
    """candourai.saimjs.com | github.com/user/repo, not the words Live/Code.
    p["url"] is the legacy pre-live_url/repo_url field."""
    live = _safe_url(p.get("live_url") or p.get("url"))
    repo = _safe_url(p.get("repo_url"))
    links = []
    if live:
        label = _latex_escape(_display_url(live))
        links.append(_href(live, label))
    if repo:
        label = _latex_escape(_display_url(repo))
        links.append(_href(repo, label))
    return _SEP.join(links)


def _join(entries: list[str], slate: bool) -> str:
    return (_GAP if slate else "\n").join(entries)


def _italic(tex: str) -> str:
    return f"\\textit{{{tex}}}"


def _role_head(title, company_tex: str, date_line: str) -> str:
    """Bold role, dates right, italic company below. No title on the CV: the company
    takes the bold line and nothing is invented (never "Role" or "None")."""
    t = _latex_escape(str(title or "").strip())
    if not t:
        return f"\\textbf{{{company_tex}}}{date_line}"
    if not company_tex:
        return f"\\textbf{{{t}}}{date_line}"
    return f"\\textbf{{{t}}}{date_line}\\\\\n\\textit{{{company_tex}}}"


def _date_range_line(start: str | None, end: str | None) -> str:
    """A one-off event with no real duration (both start and end empty/null) renders
    with no date segment at all, rather than defaulting a missing end to "Present" and
    making a hackathon look like an ongoing job."""

    def clean(v) -> str:
        t = str(v or "").strip()
        return "" if t.lower() in {"none", "null", "n/a", "na", "-", "--", "nan"} else t

    # CV/LLM text: escape like every other field
    start, end = _latex_escape(clean(start)), _latex_escape(clean(end))
    if not start and not end:
        return ""
    if not start:
        return f" \\hfill {end}"  # never "--2021"
    return f" \\hfill {start}--{end or 'Present'}"


def personalize_boilerplate(
    user: dict,
    experience_override: str | None = None,
    projects_override: str | None = None,
    summary_override: str | None = None,
    skills_override: str | None = None,
    job: dict | None = None,
) -> str:
    """Fill header placeholders from parsed CV; leave body placeholders for external LLM.

    The _override params let assemble_tailored_tex() reuse this same header/education
    logic for the in-app PDF path, where Summary/Skills/Experience/Projects come from
    the already-tailored LLM output instead of the raw, untailored MASTER CV dump.
    """
    structured = (user.get("cv") or {}).get("structured") or {}
    slate = _is_slate(user)
    name = structured.get("name") or user.get("name") or "Your Name"
    if summary_override is not None:
        summary = summary_override
    else:
        summary = (structured.get("summary") or "").strip()
        # A real LaTeX comment when there is none: escaped, it printed on the PDF.
        summary = (
            _latex_escape(summary)
            if summary
            else "% Replace with tailored summary from MASTER CV"
        )

    skills = (
        skills_override
        if skills_override is not None
        else _render_skills(structured.get("skills", []), slate)
    )

    exp_lines = []
    for exp in structured.get("experience", []):
        company = _latex_escape(exp.get("company") or "")
        date_line = _date_range_line(exp.get("start"), exp.get("end"))
        exp_lines.append(
            _role_head(exp.get("title"), company, date_line) + "\n\n"
            "\\begin{itemize}\n"
            + "\n".join(
                f"  \\item {_latex_escape(b)}" for b in exp.get("bullets", [])[:6]
            )
            + "\n\\end{itemize}\n"
        )
    experience = (
        experience_override
        if experience_override is not None
        else (
            _join(exp_lines, slate) if exp_lines else "% Add experience from MASTER CV"
        )
    )

    proj_lines = []
    for p in structured.get("projects", [])[:5]:
        name_p = _latex_escape(p.get("name") or "Project")
        url_line = _project_links_line(p)
        date_line = _date_range_line(p.get("start"), p.get("end"))
        head = f"\\textbf{{{name_p}}}{date_line}"
        if url_line:
            head += f"\\\\\n{{\\small {_italic(url_line) if slate else url_line}}}"
        proj_lines.append(
            f"{head}\n\n"
            f"\\begin{{itemize}}\n"
            + "\n".join(
                f"  \\item {_latex_escape(b)}" for b in p.get("bullets", [])[:5]
            )
            + "\n\\end{itemize}\n"
        )
    projects = (
        projects_override
        if projects_override is not None
        else (
            _join(proj_lines, slate) if proj_lines else "% Add projects from MASTER CV"
        )
    )

    edu_lines = []
    for edu in structured.get("education", []):
        degree = _latex_escape(edu.get("degree") or "Degree")
        inst = _latex_escape(edu.get("institution") or "")
        start = _latex_escape(str(edu.get("start") or "").strip())
        end = _latex_escape(str(edu.get("end") or "").strip())
        grade = _latex_escape(edu.get("grade") or "")
        grade_part = f" \\textbar{{}} {grade}" if grade else ""
        # "2020" alone is a finish year; never print a dangling "2020--".
        when = f"{start}--{end}" if start and end else (end or start)
        specialization = _latex_escape(edu.get("specialization") or "")
        if specialization and specialization.lower() not in degree.lower():
            degree = f"{degree}, {specialization}"
        dissertation = _latex_escape(edu.get("dissertation") or "")
        if dissertation:
            grade_part += f"\\\\\nDissertation: {dissertation}"
        edu_lines.append(
            f"\\textbf{{{degree}}} \\hfill {when}"
            + (f"\\\\\n{inst}{grade_part}" if inst or grade_part else "")
            + "\n\n\\vspace{3pt}"
        )
    education = "\n".join(edu_lines) if edu_lines else "% Add education from MASTER CV"

    certs = [_latex_escape(c) for c in structured.get("certifications") or [] if c]
    certifications = (
        "\\begin{itemize}\n"
        + "\n".join(f"  \\item {c}" for c in certs)
        + "\n\\end{itemize}"
        if certs
        else ""
    )
    languages = ", ".join(
        _latex_escape(x) for x in structured.get("languages") or [] if x
    )

    other = "\n\n".join(
        f"\\textbf{{{_latex_escape(s.get('title'))}}}\n\n\\begin{{itemize}}\n"
        + "\n".join(f"  \\item {_latex_escape(i)}" for i in s.get("items") or [])
        + "\n\\end{itemize}"
        for s in structured.get("other_sections") or []
    )

    tex = _boilerplate_for_user(user)
    replacements = {
        "NAME_PLACEHOLDER": _latex_escape(name),
        "{{{CONTACT_LINE}}}": _contact_line(user),
        "{{{LINKS_LINE}}}": _header_links_line(user, job),
        "{{{SUMMARY_PLACEHOLDER}}}": summary,
        "{{{SKILLS_PLACEHOLDER}}}": skills,
        "{{{EXPERIENCE_PLACEHOLDER}}}": experience,
        "{{{PROJECTS_PLACEHOLDER}}}": projects,
        "{{{EDUCATION_PLACEHOLDER}}}": education,
        "{{{CERTIFICATIONS_PLACEHOLDER}}}": certifications,
        "{{{LANGUAGES_PLACEHOLDER}}}": languages,
        "{{{OTHER_SECTIONS_PLACEHOLDER}}}": other,
    }
    return _drop_empty_sections(_strip_empty_items(_fill(tex, replacements)))


COVER_LETTER_LATEX_BOILERPLATE = r"""\documentclass[11pt, a4paper]{article}
\usepackage[a4paper, top=2cm, bottom=2cm, left=2.2cm, right=2.2cm]{geometry}
\usepackage{fontspec}
\IfFontExistsTF{Latin Modern Roman}{\setmainfont{Latin Modern Roman}[Ligatures={NoCommon,NoDiscretionary}]}{\setmainfont{DejaVu Serif}[Ligatures={NoCommon,NoDiscretionary}]}
\usepackage{microtype}
\usepackage{parskip}
\usepackage{hyperref}
\hypersetup{colorlinks=true, urlcolor=black, linkcolor=black}
\pagestyle{empty}

\begin{document}

\begin{center}
  {\large \textbf{NAME_PLACEHOLDER}}\\[2pt]
  {{{CONTACT_LINE}}}\\[2pt]
  {{{LINKS_LINE}}}
\end{center}

\vspace{1cm}
{{{DATE_PLACEHOLDER}}}

\vspace{0.5cm}
Re: {{{ROLE_PLACEHOLDER}}} at {{{COMPANY_PLACEHOLDER}}}

\vspace{0.5cm}
Dear Hiring Team,

\vspace{0.3cm}
{{{BODY_PLACEHOLDER}}}

\vspace{0.5cm}
Best regards,\\
NAME_PLACEHOLDER

\end{document}
"""


# Same font, accent colour and left header as CV_LATEX_SLATE, so letter and CV read as one set.
COVER_LETTER_LATEX_SLATE = r"""\documentclass[11pt, a4paper]{article}
\usepackage[a4paper, top=14mm, bottom=18mm, left=20mm, right=20mm]{geometry}
\usepackage{xcolor}
\definecolor{accent}{HTML}{2C4A5E}
\definecolor{ink}{HTML}{1B1B1B}
\usepackage{hyperref}
\usepackage{fontspec}
\IfFontExistsTF{Latin Modern Sans}{\setmainfont{Latin Modern Sans}[Ligatures={NoCommon,NoDiscretionary}]}{\setmainfont{DejaVu Sans}[Ligatures={NoCommon,NoDiscretionary}]}
\usepackage{microtype}
\setlength{\parindent}{0pt}
\setlength{\parskip}{0pt}
\hypersetup{colorlinks=true, urlcolor=accent, linkcolor=accent}
\pagestyle{empty}
\AtBeginDocument{\color{ink}}

\begin{document}

{\LARGE\bfseries\color{accent} NAME_PLACEHOLDER\par}
\vspace{2pt}
{\small {{{CONTACT_LINE}}}\par}
{\small {{{LINKS_LINE}}}\par}
\vspace{4pt}
{\color{accent}\rule{\linewidth}{0.4pt}}

\setlength{\parskip}{0.8em}
\vspace{0.4em}
{{{DATE_PLACEHOLDER}}}

{\bfseries\color{accent} Re: {{{ROLE_PLACEHOLDER}}} at {{{COMPANY_PLACEHOLDER}}}}

Dear Hiring Team,

{{{BODY_PLACEHOLDER}}}

Best regards,\\
NAME_PLACEHOLDER

\end{document}
"""


def assemble_cover_letter_tex(user: dict, job: dict, parsed) -> str:
    """Letter-shell template around the already-generated 4-part cover_letter (strongest
    match, concrete example, gaps named, close), no LLM call here, the writing already
    happened in generate_apply_pack_stream. Joined into paragraph form for the letter body.
    """
    structured = (user.get("cv") or {}).get("structured") or {}
    name = structured.get("name") or user.get("name") or "Your Name"

    cl = parsed.cover_letter
    from services.cover_letter import paragraphs
    from services.jd_extract import posting_company

    body = "\n\n".join(paragraphs(cl))

    tex = (
        COVER_LETTER_LATEX_SLATE if _is_slate(user) else COVER_LETTER_LATEX_BOILERPLATE
    )
    replacements = {
        "NAME_PLACEHOLDER": _latex_escape(name),
        "{{{CONTACT_LINE}}}": _contact_line(user),
        "{{{LINKS_LINE}}}": _header_links_line(user, job),
        "{{{DATE_PLACEHOLDER}}}": datetime.now(timezone.utc).strftime("%B %-d, %Y"),
        "{{{ROLE_PLACEHOLDER}}}": _latex_escape(job.get("title") or "the role"),
        "{{{COMPANY_PLACEHOLDER}}}": _latex_escape(
            posting_company(job) or "your company"
        ),
        "{{{BODY_PLACEHOLDER}}}": _latex_escape(body),
    }
    return _fill(tex, replacements)


def compile_apply_pack_cover_letter_pdf(user: dict, job: dict, parsed) -> bytes:
    from services.pdf_compile import compile_tex_to_pdf

    tex = assemble_cover_letter_tex(user, job, parsed)
    pdf_bytes, _page_count = compile_tex_to_pdf(tex)
    return pdf_bytes


def assemble_tailored_tex(user: dict, job: dict, parsed) -> tuple[str, list[str]]:
    """Deterministically merges the already-tailored LLM output (parsed: ApplyPackContent)
    into the CV boilerplate for the Download-PDF path. No LLM call here, the tailoring
    already happened in generate_apply_pack_stream. Returns (tex, dropped_names), non-empty
    when the LLM named a project or experience role that isn't real MASTER CV data, those
    entries are skipped rather than fabricated into the PDF.
    """
    structured = (user.get("cv") or {}).get("structured") or {}
    slate = _is_slate(user)
    real_projects_by_name = {
        (p.get("name") or "").strip().lower(): p
        for p in structured.get("projects", [])
        if p.get("name")
    }
    dropped: list[str] = []

    exp_lines = []
    real_roles = originals_for(
        parsed.tailored_experience, structured.get("experience", [])
    )
    for role, real_role in zip(parsed.tailored_experience, real_roles):
        if not real_role:
            dropped.append(role.company)
            continue
        company = _latex_escape(real_role.get("company") or "")
        date_line = _date_range_line(real_role.get("start"), real_role.get("end"))
        bullets_tex = "\n".join(
            f"  \\item {_latex_escape(_clean_bullet(b, real_role.get('bullets') or []))}"
            for b in role.bullets
        )
        exp_lines.append(
            _role_head(real_role.get("title"), company, date_line) + "\n\n"
            f"\\begin{{itemize}}\n{bullets_tex}\n\\end{{itemize}}\n"
        )
    experience_tex = (
        _join(exp_lines, slate) if exp_lines else "% No matching experience selected"
    )

    proj_lines = []
    for sp in parsed.selected_projects:
        real_project = real_projects_by_name.get(sp.name.strip().lower())
        if not real_project:
            dropped.append(sp.name)
            continue
        url_line = _project_links_line(real_project)
        date_line = _date_range_line(real_project.get("start"), real_project.get("end"))
        head = f"\\textbf{{{_latex_escape(real_project['name'])}}}{date_line}"
        if url_line:
            head += f"\\\\\n{{\\small {_italic(url_line) if slate else url_line}}}"
        items = "\n".join(f"  \\item {_latex_escape(b)}" for b in sp.bullets[:6])
        # LaTeX rejects an empty list: a project without bullets is its heading.
        listing = f"\\begin{{itemize}}\n{items}\n\\end{{itemize}}\n" if items else ""
        proj_lines.append(f"{head}\n\n{listing}")
    projects_tex = (
        _join(proj_lines, slate) if proj_lines else "% No matching projects selected"
    )

    summary_tex = _latex_escape((parsed.tailored_summary or "").strip()) or (
        "% Replace with tailored summary from MASTER CV"
    )

    real_categories = {
        (g.get("category") or "").strip().lower(): g.get("category")
        for g in structured.get("skills", [])
        if isinstance(g, dict) and g.get("category")
    }
    # A skill the master CV never names does not reach the PDF, even from an old stored pack.
    master_blob = json.dumps(structured, default=str)
    valid_skill_groups = []
    for sg in parsed.selected_skills:
        sg_items = [
            c
            for c in (keyword_coverage.clean_skill(i, master_blob) for i in sg.items)
            if c
        ]
        sg_items = list(dict.fromkeys(sg_items))
        if not sg_items:
            continue
        sg = sg.model_copy(update={"items": sg_items})
        real_category = real_categories.get(
            sg.category.strip().lower()
        ) or _closest_real_category(sg.category, real_categories)
        if not real_category:
            continue
        valid_skill_groups.append({"category": real_category, "items": sg.items})
    skills_tex = _render_skills(valid_skill_groups, slate)

    tex = personalize_boilerplate(
        user,
        experience_override=experience_tex,
        projects_override=projects_tex,
        summary_override=summary_tex,
        skills_override=skills_tex,
        job=job,
    )
    return tex, dropped


EXPERIENCE_BULLET_FLOOR = 3
MAX_OVERFLOW_TRIM_ITERATIONS = 8


def _trim_one_bullet(
    roles: list, cv_jobs: list, keep: set[str], typed: set[str]
) -> tuple[list, str]:
    """(roles without one bullet, that bullet), or (roles, "") when none may go. It is the
    last one that may go in the role with the most bullets above EXPERIENCE_BULLET_FLOOR.

    Lines the AI wrote go first. A line of the user's own CV goes only when no AI line is
    left in the experience. `keep` (accepted in the review) and `typed` (the user's own
    words) never go."""
    own = [
        {_same_line(t) for t in job.get("bullets") or []}
        for job in originals_for(roles, cv_jobs)
    ]

    def by_ai(r: int, b) -> bool:
        return b.text not in typed and _same_line(b.text) not in own[r]

    ai_left = any(by_ai(r, b) for r, role in enumerate(roles) for b in role.bullets)
    best = None
    for r, role in enumerate(roles):
        if len(role.bullets) <= EXPERIENCE_BULLET_FLOOR:
            continue
        free = [
            i
            for i, b in enumerate(role.bullets)
            if b.text not in keep | typed and by_ai(r, b) == ai_left
        ]
        if free and (best is None or len(role.bullets) > len(roles[best[0]].bullets)):
            best = (r, free[-1])
    if best is None:
        return roles, ""
    r, last = best
    bullets = list(roles[r].bullets)
    gone = bullets.pop(last)
    out = list(roles)
    out[r] = roles[r].model_copy(update={"bullets": bullets})
    return out, gone.text


def _extras_left_out(user: dict) -> bool:
    """The user's own template has no place for certifications, languages or other
    sections they have."""
    custom = (user.get("cv_latex_template") or "").strip()
    if not custom or custom_template_error(user):
        return False
    structured = (user.get("cv") or {}).get("structured") or {}
    return any(
        structured.get(key) and _SECTION_PLACEHOLDERS[key] not in custom
        for key in ("certifications", "languages", "other_sections")
    )


def compile_apply_pack_cv_pdf(
    user: dict,
    job: dict,
    parsed,
    keep: set[str] = frozenset(),
    typed: set[str] = frozenset(),
) -> tuple[bytes, bool, list[str], list[str]]:
    """assemble_tailored_tex() + compile, trimming experience bullets one at a time
    (most over-provisioned role first, floor at EXPERIENCE_BULLET_FLOOR) if the first
    compile runs past 1 page, recompiling after each. Projects are never dropped to
    force a page fit, the 3-4 project minimum wins over the 1-page ceiling. Returns
    (pdf_bytes, overflow, dropped_names, pdf_warns). If it cannot fit, nothing is trimmed:
    overflow is True and every line is there. See _trim_one_bullet for `keep`, `typed` and
    the order. Each trimmed line is in the warnings as "left_out: <line>".
    """
    from services.pdf_compile import compile_tex_to_pdf

    tex, dropped = assemble_tailored_tex(user, job, parsed)
    pdf_bytes, page_count = compile_tex_to_pdf(tex)

    structured = (user.get("cv") or {}).get("structured") or {}
    whole = (tex, dropped, pdf_bytes, page_count)
    current = parsed
    left_out: list[str] = []
    while page_count > 1 and len(left_out) < MAX_OVERFLOW_TRIM_ITERATIONS:
        new_experience, gone = _trim_one_bullet(
            current.tailored_experience,
            structured.get("experience") or [],
            keep,
            typed,
        )
        if not gone:
            break
        current = current.model_copy(update={"tailored_experience": new_experience})
        tex, dropped = assemble_tailored_tex(user, job, current)
        pdf_bytes, page_count = compile_tex_to_pdf(tex)
        left_out.append(gone)
    if page_count > 1:  # it does not fit anyway: give every line back
        tex, dropped, pdf_bytes, page_count = whole
        left_out = []

    # No project-drop fallback: the 3-4 project minimum wins over the 1-page ceiling.
    # Once every role is at its bullet floor and it still doesn't fit, ship it as a
    # (flagged) 2-page PDF with every selected project intact rather than silently
    # dropping below the stated minimum to force a single page.
    from services.apply_pack_backstops import (
        check_pdf_bytes,
        find_bare_pipes,
        find_source_issues,
    )

    _, sections = _normalize_template_prefs(user)
    expect = {
        "contact": [c for c in (structured.get("email"), structured.get("phone")) if c],
        "headings": [_SECTION_TITLES[k] for k in sections],
    }
    pdf_warns = check_pdf_bytes(pdf_bytes, page_count=page_count, expect=expect)
    latex_warns = find_bare_pipes(tex) + find_source_issues(tex)
    warns = pdf_warns + latex_warns
    warns += [f"left_out: {line}" for line in left_out]
    if _extras_left_out(user):
        warns.append("extras_not_in_template")
    if custom_template_error(user):
        warns.insert(0, "custom_template_skipped")
    if warns:
        print(f"[apply_pack] pdf/latex checks: {warns}", flush=True)
    return pdf_bytes, page_count > 1, dropped, warns


def format_boilerplate_section(user: dict, job: dict) -> str:
    filename = suggested_tex_filename(user, job)
    body = personalize_boilerplate(user, job=job)
    custom_warning = (
        "WARNING: custom .tex template in use. The pipe-rendering/ligature fix "
        "(fontspec Ligatures={NoCommon,NoDiscretionary}, \\clubpenalty/\\widowpenalty) is "
        "NOT applied to custom templates; check the header manually.\n\n"
        if (user.get("cv_latex_template") or "").strip()
        else ""
    )
    return f"""
{custom_warning}LATEX BOILERPLATE, compilable .tex starting point (tailor body for this role)
{"=" * 42}
Suggested filename: {filename}
Compile: xelatex {filename}   (or paste into Overleaf → Recompile)

Rules for the external LLM:
- Keep \\documentclass, \\usepackage, geometry, and section structure UNCHANGED.
- Replace Summary, Skills groups, Experience bullets, Key Projects, and Education
  using ONLY MASTER CV facts, reordered/emphasized for this JD.
- Escape LaTeX specials in text: % → \\%, & → \\&, _ → \\_ (except in \\texttt).
- Do not invent metrics, tools, or roles not in MASTER CV.

```latex
{body}
```
""".strip()


# ── cache warm-up ───────────────────────────────────────────────────────────
# The PDF jail has no network, so every class, package and font file a template needs must
# already be in the Tectonic cache. Tectonic fetches those lazily, so one real document per
# template, with every shape and glyph a letter can use, is what fills the cache.
_WARM_TEXT = "Zoë Müller, São Paulo, Łódź, Åsa, François, €120 £90 • AT&T 50% #1 a_b {x} [y] $5 ~ ^ \\ “quoted” – dash"
_WARM_SHAPES = (
    "\n\\par\\textbf{Bold} \\textit{Italic} \\textbf{\\textit{Bold italic}} "
    "{\\small small} {\\footnotesize footnote} {\\large large} {\\LARGE Large}\\par\n"
    + _latex_escape(_WARM_TEXT)
    + "\n"
)


def _warm_user(preset: str) -> dict:
    return {
        "name": "Zoë Müller",
        "cv_template_preset": preset,
        "cv": {
            "structured": {
                "name": "Zoë Müller",
                "email": "zoe@example.com",
                "phone": "+353 1 000 0000",
                "location": "São Paulo",
                "summary": _WARM_TEXT,
                "skills": [{"category": "Languages", "items": ["Python", "C++"]}],
                "experience": [
                    {
                        "title": "Engineer",
                        "company": "AT&T Łódź",
                        "start": "2020",
                        "end": "Present",
                        "bullets": [_WARM_TEXT],
                    }
                ],
                "projects": [{"name": "Åsa's tool", "bullets": [_WARM_TEXT]}],
                "education": [
                    {
                        "degree": "BSc",
                        "institution": "Université François",
                        "start": "2016",
                        "end": "2020",
                    }
                ],
            }
        },
    }


def _with_shapes(tex: str) -> str:
    return tex.replace("\\end{document}", _WARM_SHAPES + "\\end{document}")


def warm_documents() -> list[tuple[str, str]]:
    """(template name, finished TeX) for every built-in template, one each.

    Used by scripts/warm_tex_cache.py at deploy and by the startup self-check, so a cold
    cache turns Admin health red before a user's download fails."""
    from types import SimpleNamespace

    job = {"title": "Engineer", "company": "AT&T Łódź"}
    letter = SimpleNamespace(
        cover_letter=SimpleNamespace(
            strongest_match=_WARM_TEXT,
            concrete_example=_WARM_TEXT,
            why_this_job=_WARM_TEXT,
            close=_WARM_TEXT,
        )
    )
    docs = [
        ("CV_LATEX_SLATE", personalize_boilerplate(_warm_user("slate"))),
        ("CV_LATEX_BOILERPLATE", personalize_boilerplate(_warm_user("classic"))),
        (
            "COVER_LETTER_LATEX_SLATE",
            assemble_cover_letter_tex(_warm_user("slate"), job, letter),
        ),
        (
            "COVER_LETTER_LATEX_BOILERPLATE",
            assemble_cover_letter_tex(_warm_user("classic"), job, letter),
        ),
    ]
    # A user's own template may be a plain article: it loads fonts none of the above do.
    docs += [
        (
            f"PLAIN_ARTICLE_{size}PT",
            f"\\documentclass[{size}pt]{{article}}\\begin{{document}}\\end{{document}}",
        )
        for size in (10, 11, 12)
    ]
    return [(name, _with_shapes(tex)) for name, tex in docs]
