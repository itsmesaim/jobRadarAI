"""
CV parsing service.

Two steps:
1. Extract raw text from PDF using PyMuPDF (fast, no API call)
2. Send raw text to LLM → returns structured CV as JSON

The structured JSON is what gets stored in MongoDB and used
for rating + CV tailoring in Week 2.
"""

import asyncio
import codecs
import io
import logging
import re
import zipfile

import fitz  # PyMuPDF
from docx import Document as DocxDocument
from docx.oxml.ns import qn
from odf import teletype
from odf.opendocument import load as load_odf
from odf.text import A as OdfLink
from langchain_core.messages import HumanMessage, SystemMessage

from services import cv_truth
from services.keyword_coverage import skill_limit
from services.sandbox import run_limited
from services.ai_models import ModelUnavailableError, pick_llm
from services.ai_usage import record_from_llm_response
from services.llm import get_llm, json_object, text_of
from services.language import CV_NOT_ENGLISH, looks_english
from services.prompt_safety import fence
from services.tracing import trace

log = logging.getLogger(__name__)


# ── Step 1: file bytes → raw text (format-specific) ──────
_MIN_FONT_PT = 3  # smaller than this nobody can read
_MIN_CONTRAST = 24  # of 255: below this the text cannot be told from what is behind it
_DPI = 100
# Limits on what a file may ask for. A CV is a few A4 pages (595 x 842 points).
_MAX_PAGES = 40
_MAX_PAGE_AREA = 4_000_000  # points squared: eight A4 pages' worth on one sheet
_MAX_XML_BYTES = 5 * 1024 * 1024  # the unpacked text of a Word or ODT file
_TOO_BIG = (
    "This file is far larger inside than a CV. Save it as a normal PDF and upload that."
)


def _visible_text(page) -> str:
    """page.get_text(), leaving out text a person cannot see (white on white, 1pt): it is
    there to be read by a program only. White text on a dark sidebar stays."""
    pix = page.get_pixmap(dpi=_DPI, colorspace=fitz.csGRAY, alpha=False)
    pixels, zoom = pix.samples, _DPI / 72

    def seen(span) -> bool:
        if span["size"] < _MIN_FONT_PT:
            return False
        box = (fitz.Rect(span["bbox"]) * page.rotation_matrix) * zoom
        box = box.irect & fitz.IRect(0, 0, pix.width, pix.height)
        if box.is_empty:
            return True  # off the rendered page: nothing to judge by
        low, high = 255, 0
        for y in range(box.y0, box.y1):
            row = pixels[y * pix.stride + box.x0 : y * pix.stride + box.x1]
            low, high = min(low, min(row)), max(high, max(row))
        return high - low >= _MIN_CONTRAST

    lines, hidden = [], False
    for block in page.get_text("dict", flags=fitz.TEXTFLAGS_TEXT)["blocks"]:
        for line in block.get("lines", []):
            kept = []
            for span in line["spans"]:
                if not span["text"].strip() or seen(span):
                    kept.append(span["text"])
                else:
                    hidden = True
            lines.append("".join(kept))
    # Untouched unless something was hidden, so a normal CV reads exactly as before.
    return "\n".join(lines) + "\n" if hidden else page.get_text()


def extract_text_from_pdf(pdf_bytes: bytes) -> str:
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    if doc.needs_pass:
        doc.close()
        raise ValueError(
            "This PDF is password protected. Save a copy without a password and upload that."
        )
    pages = []
    link_notes = []
    for page in doc.pages(0, min(len(doc), _MAX_PAGES)):
        if page.rect.width * page.rect.height > _MAX_PAGE_AREA:
            raise ValueError(_TOO_BIG)
        pages.append(_visible_text(page))
        # get_text() only returns visible text, a hyperlinked label like "LinkedIn"
        # carries its URL as a link annotation, not in the text stream, so the LLM
        # parser never sees it unless it's spliced in separately here.
        for link in page.get_links():
            uri = link.get("uri")
            if link.get("kind") == fitz.LINK_URI and uri:
                # An icon link has no text under it, the address still matters.
                label = page.get_textbox(link["from"]).strip() or "link"
                link_notes.append(f"[{label}: {uri}]")
    doc.close()
    raw = "\n".join(pages).strip()
    if not raw:
        raise ValueError("PDF appears to be empty or scanned (no extractable text).")
    if link_notes:
        raw += "\n\n" + "\n".join(link_notes)
    return raw


def _with_links(raw: str, urls) -> str:
    """Append web addresses that are not already written out in the text."""
    notes = [
        f"[link: {url}]"
        for url in dict.fromkeys(str(u or "") for u in urls)
        if url.startswith(("http://", "https://")) and url not in raw
    ]
    return raw + ("\n\n" + "\n".join(notes) if notes else "")


def _rgb(value: str | None) -> tuple[int, int, int] | None:
    if not value or len(value) != 6:
        return None
    try:
        return tuple(int(value[i : i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return None


def _on(element) -> bool:
    return element.get(qn("w:val")) not in ("0", "false", "off")


def _drop_hidden_runs(doc, root) -> None:
    """Remove the runs of a Word file that a person cannot see: marked hidden, under 3pt,
    or the colour of what is behind them. As in PDFs, light text on a dark fill stays.
    """
    styles = doc.styles.element
    by_id = {s.get(qn("w:styleId")): s for s in styles.findall(qn("w:style"))}
    defaults = styles.find(f"{qn('w:docDefaults')}/{qn('w:rPrDefault')}/{qn('w:rPr')}")
    default_paragraph = next(
        (
            s
            for s in by_id.values()
            if s.get(qn("w:type")) == "paragraph" and s.get(qn("w:default")) == "1"
        ),
        None,
    )
    background = doc.element.find(qn("w:background"))
    page = _rgb(None if background is None else background.get(qn("w:color")))

    def chain(style_id):
        seen = set()
        while style_id in by_id and style_id not in seen:
            seen.add(style_id)
            yield by_id[style_id]
            based = by_id[style_id].find(qn("w:basedOn"))
            style_id = None if based is None else based.get(qn("w:val"))

    def style_of(element, props: str, ref: str):
        found = element.find(f"{qn(props)}/{qn(ref)}")
        return None if found is None else found.get(qn("w:val"))

    def hidden(run, paragraph) -> bool:
        para_style = style_of(paragraph, "w:pPr", "w:pStyle")
        if para_style is None and default_paragraph is not None:
            para_style = default_paragraph.get(qn("w:styleId"))
        # Nearest first: the run itself, its style, the paragraph's style, the defaults.
        layers = [run.find(qn("w:rPr"))]
        for style_id in (style_of(run, "w:rPr", "w:rStyle"), para_style):
            layers += [s.find(qn("w:rPr")) for s in chain(style_id)]
        layers.append(defaults)

        def prop(name):
            for layer in layers:
                if layer is not None and (found := layer.find(qn(name))) is not None:
                    return found
            return None

        for name in ("w:vanish", "w:webHidden"):
            if (flag := prop(name)) is not None and _on(flag):
                return True
        size = prop("w:sz")
        if size is not None:
            half_points = size.get(qn("w:val")) or ""
            if half_points.isdigit() and int(half_points) < _MIN_FONT_PT * 2:
                return True
        color = prop("w:color")
        ink = _rgb(None if color is None else color.get(qn("w:val")))
        if ink is None:
            return False

        # What is behind: highlight, then shading of the run, paragraph, cell or page.
        mark = prop("w:highlight")
        if mark is not None and mark.get(qn("w:val")) not in ("none", "white"):
            return False
        shades = [prop("w:shd"), paragraph.find(f"{qn('w:pPr')}/{qn('w:shd')}")]
        for parent in paragraph.iterancestors():
            if parent.tag == qn("w:tc"):
                shades.append(parent.find(f"{qn('w:tcPr')}/{qn('w:shd')}"))
            if parent.tag == qn("w:tbl"):
                # A table style can fill cells in ways not worked out here: keep the text.
                if style_of(parent, "w:tblPr", "w:tblStyle") not in (None, "TableGrid"):
                    return False
                shades.append(parent.find(f"{qn('w:tblPr')}/{qn('w:shd')}"))
        behind = page or (255, 255, 255)
        for shade in shades:
            if shade is None:
                continue
            if shade.get(qn("w:themeFill")):
                return False
            if fill := _rgb(shade.get(qn("w:fill"))):
                behind = fill
                break
        return max(abs(a - b) for a, b in zip(ink, behind)) < _MIN_CONTRAST

    for paragraph in list(root.iter(qn("w:p"))):
        for run in list(paragraph.iter(qn("w:r"))):
            if hidden(run, paragraph):
                run.getparent().remove(run)


def _check_unpacked_size(file_bytes: bytes) -> None:
    """Refuse a Word or ODT file whose XML unpacks to far more than any CV. zipfile
    stops at the size a file declares, so a false size cannot get past this."""
    with zipfile.ZipFile(io.BytesIO(file_bytes)) as z:
        xml = sum(i.file_size for i in z.infolist() if i.filename.endswith(".xml"))
    if xml > _MAX_XML_BYTES:
        raise ValueError(_TOO_BIG)


# Where Word keeps a second copy of a text box for older readers.
_FALLBACK = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"


def _docx_lines(root) -> list[str]:
    """One line per paragraph, in document order: body, tables inside tables, text boxes
    and content controls alike. A merged cell is one element, so it is read once."""
    text_tags = {qn("w:t"): None, qn("w:tab"): "\t", qn("w:br"): "\n", qn("w:cr"): "\n"}
    lines: dict = {}
    for node in root.iter(*text_tags):
        if node.tag == qn("w:tab") and node.getparent().tag != qn("w:r"):
            continue  # a tab stop setting, not a tab
        if next(node.iterancestors(_FALLBACK), None) is not None:
            continue
        paragraph = next(node.iterancestors(qn("w:p")), None)
        lines.setdefault(paragraph, []).append(text_tags[node.tag] or node.text or "")
    return [line for parts in lines.values() if (line := "".join(parts)).strip()]


def extract_text_from_docx(file_bytes: bytes) -> str:
    _check_unpacked_size(file_bytes)
    doc = DocxDocument(io.BytesIO(file_bytes))
    headers, footers = [], []
    for rel in doc.part.rels.values():
        for found, kind in ((headers, "/header"), (footers, "/footer")):
            if not rel.is_external and rel.reltype.endswith(kind):
                found.append(rel.target_part.element)
    for root in (doc.element.body, *headers, *footers):
        _drop_hidden_runs(doc, root)
    body = _docx_lines(doc.element.body)
    # First-page and even-page headers usually repeat the default one: read each once.
    above = dict.fromkeys("\n".join(_docx_lines(h)) for h in headers)
    below = dict.fromkeys("\n".join(_docx_lines(f)) for f in footers)
    raw = "\n".join([*above, *body, *below]).strip()
    if not raw:
        raise ValueError("Word document appears to be empty.")
    # The text above has no hyperlink addresses. Contact links often sit in the header.
    parts = [doc.part]
    for section in doc.sections:
        if not section.header.is_linked_to_previous:
            parts.append(section.header.part)
    urls = (
        rel.target_ref
        for part in parts
        for rel in part.rels.values()
        if rel.is_external and rel.reltype.endswith("/hyperlink")
    )
    return _with_links(raw, urls)


def extract_text_from_odt(file_bytes: bytes) -> str:
    _check_unpacked_size(file_bytes)
    doc = load_odf(io.BytesIO(file_bytes))
    raw = teletype.extractText(doc.text).strip()
    if not raw:
        raise ValueError("ODT document appears to be empty.")
    urls = (a.getAttribute("href") for a in doc.getElementsByType(OdfLink))
    return _with_links(raw, urls)


def _read_as_windows(error: UnicodeDecodeError) -> tuple[str, int]:
    """Bytes that are not UTF-8 are read as Windows-1252, which older editors save."""
    bad = error.object[error.start : error.end]
    return bad.decode("cp1252", errors="ignore"), error.end


codecs.register_error("read_as_windows", _read_as_windows)


def extract_text_from_plain(file_bytes: bytes) -> str:
    """Covers .txt and .tex, both are just plain text to the parser."""
    if file_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
        raw = file_bytes.decode("utf-16", errors="ignore").strip()
    else:
        raw = file_bytes.decode("utf-8-sig", errors="read_as_windows").strip()
    if not raw:
        raise ValueError("File appears to be empty.")
    control = sum(c < " " and c not in "\t\n\r\f" for c in raw)
    if control > len(raw) * 0.05:
        raise ValueError("This is not a readable text file. Upload a PDF or Word CV.")
    return raw


_EXTRACTORS = {
    "pdf": extract_text_from_pdf,
    "docx": extract_text_from_docx,
    "odt": extract_text_from_odt,
    "txt": extract_text_from_plain,
    "tex": extract_text_from_plain,
}


def extract_text(file_bytes: bytes, extension: str) -> str:
    extractor = _EXTRACTORS.get(extension.lower().lstrip("."))
    if not extractor:
        raise ValueError(f"Unsupported CV file format: .{extension}")
    try:
        return extractor(file_bytes)
    except (ValueError, MemoryError):
        raise
    except Exception as e:  # each format's library has its own "broken file" error
        raise ValueError(
            "Invalid file: it is empty, damaged, or not really a "
            f".{extension.lower().lstrip('.')} file. Save your CV again and upload that."
        ) from e


# ── Step 2: raw text → structured JSON via LLM ──────────
SYSTEM_PROMPT = """
You are a CV parser. Extract structured information from the CV text provided.

Return ONLY valid JSON, no markdown, no backticks, no explanation.

The JSON must follow this exact structure:
{
  "name": "string",
  "email": "string or null",
  "phone": "string or null",
  "location": "string or null",
  "summary": "string, the professional summary or objective, all of its paragraphs",
  "links": {
    "website": "personal site/portfolio URL exactly as written, or null",
    "github": "GitHub profile URL exactly as written, or null",
    "linkedin": "LinkedIn profile URL exactly as written, or null"
  },
  "skills": [
    {"category": "string, e.g. Backend, Frontend, Cloud & DevOps, Machine Learning", "items": ["skill1", "skill2"]}
  ],
  "experience": [
    {
      "title": "string",
      "kind": "job, or leadership for a role in a club, society, hackathon or volunteer group",
      "company": "string, the organization name only, never append an event/context description with a pipe or dash",
      "start": "string e.g. 2022, or null if this was a one-off event with no real duration",
      "end": "string e.g. 2025 or Present, or null if this was a one-off event with no real duration",
      "bullets": ["bullet1", "bullet2"]
    }
  ],
  "projects": [
    {
      "name": "string",
      "description": "string, one sentence summary",
      "tech": ["tech1", "tech2"],
      "bullets": ["bullet1", "bullet2"],
      "live_url": "deployed/demo link exactly as written, or null",
      "repo_url": "source code/GitHub repo link exactly as written, or null"
    }
  ],
  "education": [
    {
      "degree": "string",
      "institution": "string",
      "start": "string",
      "end": "string",
      "grade": "string or null",
      "specialization": "string or null, a Minor/Honours/concentration explicitly listed for this degree, e.g. 'Minor (Honours) in AI & ML in Healthcare', null if none is written",
      "dissertation": "string or null, the dissertation or thesis title written for this degree"
    }
  ],
  "languages": ["English", "etc"],
  "certifications": [],
  "other_sections": [{"title": "the heading as written, e.g. Publications", "items": ["item1", "item2"]}]
}

Rules:
- Extract ONLY what is actually in the CV. Never invent or assume.
- If a field is missing, use null for strings or [] for arrays.
- skills should be individual technologies/tools, not sentences, grouped under the
  candidate's own natural categories (or close to them). Put anything that doesn't fit
  a clear category under "Other" rather than forcing it somewhere it doesn't belong.
- Keep a limit the CV puts on a skill, word for word, on each skill it covers:
  "PostgreSQL (familiar)", "PyTorch (coursework)".
- Keep bullet points exactly as written in the CV, in its own language. Never translate.
- other_sections: every section that has no field above (publications, awards, memberships,
  patents, courses, conferences, interests and so on), each item exactly as written. Leave out
  references: they hold other people's details.
- links/live_url/repo_url: only fill these in if a URL is actually written in the CV
  text, verbatim, never construct or guess one (e.g. never invent a github.com/username
  URL just because a username is mentioned elsewhere). null if not present. Hyperlinked
  labels appear as "[Label: URL]" notes near the end of the text, e.g. "[LinkedIn:
  https://...]", match those to the right field by label the same as any other URL
  written in the CV.
- specialization: capture a Minor, Honours designation, or concentration ONLY if the CV
  explicitly names one for that specific degree, as its own field, not folded into
  "degree". null if the degree line doesn't mention one, never guess or infer.
- The contact block has been replaced with [REDACTED_PHONE] / [REDACTED_EMAIL]
  placeholders, leave "phone" and "email" as null, they're filled in locally.
""".strip()


def flatten_skills(skills: list) -> list[str]:
    """skills is either the categorized shape ([{"category": ..., "items": [...]}]) or
    the older flat list[str] shape (CVs parsed before categorization existed), flattens
    either into a plain list of skill names for callers that just need the names, not
    the grouping (rating prompts, keyword matching, skill counts)."""
    if not skills:
        return []
    if isinstance(skills, dict):
        skills = [skills]
    if isinstance(skills[0], dict):
        return [
            s
            for group in skills
            if isinstance(group, dict)
            for s in (group.get("items") or [])
            if isinstance(s, str)
        ]
    return [s for s in skills if isinstance(s, str)]


# Search queries, not the full CV skill dump. Long parenthetical names
# ("GANs (Generative Adversarial Networks, ...)") make Indeed/Jooble return 0.
_SEARCH_SKILL_CAP = 8
_SEARCH_SKILL_MAX_LEN = 32
_SEARCH_SKILL_SKIP = {
    "html5",
    "css3",
    "git",
    "github",
    "git / github",
    "postman",
    "agile",
    "agile / scrum",
    "scrum",
    "performance optimisation",
    "technical documentation",
}


def search_skills_from_cv(skills: list) -> list[str]:
    """Short skill names for job-board search queries. One lead skill per
    category when grouped, else first N short names from a flat list."""
    if not skills:
        return []
    if isinstance(skills, dict):
        skills = [skills]
    picked: list[str] = []
    seen: set[str] = set()

    def consider(name: str) -> None:
        s = name.strip()
        if not s or len(s) > _SEARCH_SKILL_MAX_LEN:
            return
        key = s.lower()
        if key in seen or key in _SEARCH_SKILL_SKIP:
            return
        seen.add(key)
        picked.append(s)

    if isinstance(skills[0], dict):
        for group in skills:
            if not isinstance(group, dict) or len(picked) >= _SEARCH_SKILL_CAP:
                break
            for item in group.get("items") or []:
                if isinstance(item, str):
                    consider(item)
                    if item.strip() in picked:
                        break
    else:
        for item in skills:
            if len(picked) >= _SEARCH_SKILL_CAP:
                break
            if isinstance(item, str):
                consider(item)
    return picked[:_SEARCH_SKILL_CAP]


# One line only: a match across lines glued a date range to the number below it.
_PHONE_RE = re.compile(r"\+?\d(?:[\d\-.()]|[^\S\r\n]){7,}\d")
# 64 is the longest name an address may have. Without an end, a long line freezes the app.
_EMAIL_RE = re.compile(r"[\w.+-]{1,64}@[\w-]+\.[\w.-]+")
_MINOR_HONOURS_RE = re.compile(
    r"\b(minor|honours|honors|concentration)\b", re.IGNORECASE
)


def _is_phone(candidate: str) -> bool:
    """False for dates such as "2018 - 2022" or "03.2009 - 11.2011": a year plus
    nothing but years, months and days. A leading + is always a phone."""
    if candidate.startswith("+"):
        return True
    groups = re.findall(r"\d+", candidate)
    years = [g for g in groups if re.fullmatch(r"(?:19|20)\d\d", g)]
    return not years or any(len(g) > 2 and g not in years for g in groups)


def _redact_contact_details(text: str) -> str:
    """Mask phone numbers and emails before the text leaves the server."""
    text = _EMAIL_RE.sub("[REDACTED_EMAIL]", text)
    return _PHONE_RE.sub(
        lambda m: "[REDACTED_PHONE]" if _is_phone(m.group()) else m.group(), text
    )


def _extract_contact_details(text: str) -> tuple[str | None, str | None]:
    """Pull the real phone/email locally, never sent to the LLM."""
    email_match = _EMAIL_RE.search(text)
    phones = (m.group() for m in _PHONE_RE.finditer(text) if _is_phone(m.group()))
    return (
        next(phones, None),
        email_match.group(0) if email_match else None,
    )


@trace("parse_cv_with_llm", "llm")
async def parse_cv_with_llm(raw_text: str, user: dict | None = None) -> dict:
    user = user or {}
    user_id = str(user.get("_id", "")) or None
    picked = await pick_llm(user, "cv_parsing", get_llm)
    llm, provider = picked.llm, picked.provider

    redacted_text = _redact_contact_details(raw_text)
    messages = [
        SystemMessage(content=SYSTEM_PROMPT),
        HumanMessage(content=f"Parse this CV:\n\n{fence('CV TEXT', redacted_text)}"),
    ]

    try:
        response = await llm.ainvoke(messages)
    except ModelUnavailableError:
        raise
    except Exception as e:
        # Raw provider error stays in the logs; users get a plain message.
        log.warning("CV parsing LLM call failed (%s/%s): %r", provider, picked.model, e)
        raise ValueError("CV parsing failed. Please try again in a minute.") from e
    model = (
        getattr(llm, "model", None) or getattr(llm, "model_name", None) or picked.model
    )
    model = str(model or "unknown")
    if user_id:
        await record_from_llm_response(
            user_id,
            response,
            operation="cv_parse",
            provider=provider,
            model=model,
        )
    try:
        answer = json_object(text_of(response))
        parsed = tidy_cv(answer)
    except ValueError as e:
        # The answer is the user's CV: not in the log, and no use to them on the screen.
        log.warning("CV parsing answer was not JSON (%s/%s)", provider, model)
        raise ValueError(
            "We could not read your CV this time. Please try again in a minute."
        ) from e

    phone, email = _extract_contact_details(raw_text)
    parsed["phone"] = phone
    parsed["email"] = email
    parsed["parsed_by_model"] = f"{provider}:{model}"

    # Deterministic backstop, not another prompt ask: the LLM can miss a minor/honours
    # line, this can't recover the text, but it can at least flag the CV for review
    # instead of the gap staying invisible (surfaced via Settings' existing CV review
    # banner for auto-filled fields).
    parsed.pop("parse_warnings", None)  # ours to fill, never the model's
    # In a thread: with many skills and a long CV these take seconds.
    await asyncio.to_thread(keep_limits, parsed, raw_text)
    warnings = _lost_parts(parsed, raw_text)
    for section in _ENTRIES:
        value = answer.get(section)
        if any(
            isinstance(v, str) for v in (value if isinstance(value, list) else [value])
        ):
            warnings.append(
                f"We kept your {section} as plain text, because we could not split it into "
                "its details. Check it in your CV details."
            )
    education = parsed.get("education") or []
    has_specialization = any((edu or {}).get("specialization") for edu in education)
    if education and not has_specialization and _MINOR_HONOURS_RE.search(raw_text):
        warnings.append(
            "Your CV mentions a Minor/Honours/concentration but we couldn't confidently "
            "extract it into the Education section, please check and add it manually if needed."
        )
    if warnings:
        parsed["parse_warnings"] = warnings

    return parsed


# Keys that only say what their value is. Any other key may be a name, and is kept.
_LABELS = {"name", "title", "category", "skill", "language", "level", "text", "url"}


def _plain_text(value) -> str:
    """One line of text from whatever the model put there: {"irish": "fluent"} gives
    "irish: fluent"."""
    if isinstance(value, dict):
        value = [
            t if k in _LABELS else f"{k}: {t}"
            for k, v in value.items()
            if (t := _plain_text(v))
        ]
    if isinstance(value, list):
        return ", ".join(t for v in value if (t := _plain_text(v)))
    return "" if value is None else str(value).strip()


def _texts(value) -> list[str]:
    if isinstance(value, str):
        value = value.splitlines()
    items = value if isinstance(value, list) else [value]
    return [t for v in items if (t := _plain_text(v))]


def _listed(value) -> list[str]:
    """The same, where one text holds several things: "React, Node"."""
    if isinstance(value, str):
        value = re.split(r"[,;\n]\s*", value)
    return _texts(value)


# Per section: the field that names an entry, its other fields, and those that are lists.
_ENTRIES = {
    "experience": ("company", ("title", "start", "end"), ("bullets",)),
    "projects": ("name", ("description",), ("tech", "bullets")),
    "education": ("degree", ("institution", "start", "end"), ()),
}


def _entries(value, section: str) -> list[dict]:
    """The entries of a section as dicts. Plain text becomes an entry with that text as its
    name and any further lines as its bullets."""
    name, fields, lists = _ENTRIES[section]
    if isinstance(value, dict) and not value.keys() & {name, *fields, *lists}:
        out = []
        for (
            key,
            entry,
        ) in value.items():  # {"Acme": {...}}: the key goes in a free field
            if not isinstance(entry, dict):
                entry = (
                    {"bullets": _texts(entry)}
                    if lists
                    else {fields[0]: _plain_text(entry)}
                )
            free = next((f for f in (name, fields[0]) if not entry.get(f)), None)
            if key in map(_plain_text, entry.values()):
                out.append(dict(entry))
            elif free:
                out.append({**entry, free: key})
            else:
                out.append({**entry, name: f"{_plain_text(entry[name])} ({key})"})
        return out
    if isinstance(value, str) and section != "experience":
        value = value.splitlines()
    out = []
    for item in value if isinstance(value, list) else [value]:
        if isinstance(item, dict):
            if item:
                out.append(dict(item))
        elif lines := _texts(item):
            entry = {name: lines[0], **dict.fromkeys(fields, "")}
            if lists:
                entry["bullets"] = lines[1:]
            else:
                entry[name] = ", ".join(lines)
            out.append(entry)
    return out


def links_by_kind(value) -> dict:
    """The links by kind, each one text, from a dict, a list or plain text. Those without a
    field of their own are kept under "other"."""
    if isinstance(value, dict):
        out = {k: v for k, v in value.items() if v is None or isinstance(v, str)}
        value = [v for k, v in value.items() if k not in out]
    else:
        out = {}
    other = []
    for url in re.split(r"[\s,;]+", "\n".join(_texts(value))):
        kind = next((k for k in ("github", "linkedin") if f"{k}.com" in url), "website")
        if "." in url and not out.get(kind):
            out[kind] = url
        elif url:
            other.append(url)
    return {**out, "other": other} if other else out


def _skills(value) -> list:
    if isinstance(value, dict) and "items" not in value:  # {"Backend": ["Python"]}
        value = [{"category": k, "items": v} for k, v in value.items()]
    groups, loose = [], []
    for s in value if isinstance(value, list) else [value]:
        if isinstance(s, dict) and "items" in s:
            category = _plain_text(s.get("category")) or "Other"
            groups.append({**s, "category": category, "items": _listed(s["items"])})
        elif isinstance(s, dict) and any(isinstance(v, list) for v in s.values()):
            # other field names: each list is a group, named by the rest or by its key
            rest = _plain_text({k: v for k, v in s.items() if not isinstance(v, list)})
            lists = {k: _texts(v) for k, v in s.items() if isinstance(v, list)}
            for key, items in lists.items():
                name = rest if rest and len(lists) == 1 else f"{rest} {key}".strip()
                groups.append({"category": name, "items": items})
        else:
            loose += _listed(s) if isinstance(value, str) else _texts(s)
    if groups and loose:
        groups.append({"category": "Other", "items": loose})
    return groups or loose  # a flat list, as older CVs have, stays one


def tidy_cv(cv: dict) -> dict:
    """A parsed CV in the shape every page reads: lists are lists and never null, and the
    values in them are text. Nothing that says something is dropped."""
    cv = dict(cv)
    for section, (_, _, lists) in _ENTRIES.items():
        entries = _entries(cv.get(section), section)
        for entry in entries:
            for k, v in entry.items():
                if k not in lists and v is not None and not isinstance(v, (str, bool)):
                    entry[k] = _plain_text(v)
            for k in lists:
                entry[k] = (_listed if k == "tech" else _texts)(entry.get(k))
        cv[section] = entries
    for key in ("languages", "certifications"):
        value = cv.get(key)
        if isinstance(value, dict) and not value.keys() & {"name", "title", "language"}:
            value = [
                f"{k}: {t}" if (t := _plain_text(v)) else k for k, v in value.items()
            ]
        cv[key] = _texts(value)
    for key in ("name", "location", "summary"):
        if cv.get(key) is not None and not isinstance(cv[key], str):
            cv[key] = _plain_text(cv[key])
    cv["links"] = links_by_kind(cv.get("links"))
    cv["skills"] = _skills(cv.get("skills"))

    other = cv.pop("other_sections", None)
    if isinstance(other, dict) and "items" not in other:  # {"Awards": [...]}
        other = [other]
    sections = []
    for s in other if isinstance(other, list) else [other]:
        if not isinstance(s, dict):
            found = {"Other": s}
        elif title := _plain_text(s.get("title") or s.get("name")):
            rest = {k: v for k, v in s.items() if k not in ("title", "name")}
            found = {title: s["items"] if "items" in s else rest}
        else:
            found = {"Other" if k == "items" else k: v for k, v in s.items()}
        sections += [
            {"title": title, "items": items}
            for title, v in found.items()
            if (items := _texts(v))
        ]
    if sections:
        cv["other_sections"] = sections
    return cv


def _said(value, keys: bool = False) -> set[str]:
    """Every word in a parsed CV or a part of it, with `keys` also those in its keys."""
    if isinstance(value, dict):
        value = [*value.values(), *(value if keys else ())]
    if isinstance(value, list):
        return set().union(*(_said(v, keys) for v in value))
    return set(re.findall(r"\w+", str(value or "").casefold()))


def missing_parts(new: dict, old: dict, raw_text: str) -> list[str]:
    """Warnings for what the old CV had and this file still has, but this reading does not:
    most of its words are in the file, and most of those were not read."""
    words, read = _said(raw_text), _said(new)
    out = []
    for part in (*_ENTRIES, "skills", "languages", "certifications", "other_sections"):
        gone = []
        for entry in old.get(part) or []:
            said = _said(entry)
            there = said & words
            if len(there) > len(said) / 2 and len(there - read) > len(there) / 2:
                name = _ENTRIES[part][0] if part in _ENTRIES else "title"
                name = entry.get(name) if isinstance(entry, dict) else entry
                gone.append(_plain_text(name) or _plain_text(entry)[:60])
        if gone:
            out.append(
                f"We could not read all {part.replace('_', ' ')} in this file. Missing: "
                f"{', '.join(gone)}. Check your CV details, or upload the file again."
            )
    return out


def other_sections_text(structured: dict) -> str:
    """Publications, awards and so on, for a prompt. Empty when the CV has none."""
    return "\n".join(
        f"  {s.get('title')}:\n" + "\n".join(f"    - {i}" for i in s.get("items") or [])
        for s in structured.get("other_sections") or []
    )


def cv_is_english(structured: dict) -> bool:
    lines = [structured.get("summary") or "", other_sections_text(structured)]
    for entry in [
        *(structured.get("experience") or []),
        *(structured.get("projects") or []),
    ]:
        lines += [entry.get("description") or "", *(entry.get("bullets") or [])]
    return looks_english("\n".join(lines))


def keep_limits(parsed: dict, raw_text: str) -> None:
    """Put back a limit ("(familiar)", "(coursework)") the model dropped from a skill."""
    text = re.sub(  # a note over two lines
        r"(?<![ \t])[ \t]*\n[ \t]*(?=[a-z])", " ", raw_text
    )
    for group in parsed.get("skills") or []:
        if isinstance(group, dict) and isinstance(group.get("items"), list):
            group["items"] = [
                (
                    f"{i} ({limit})"
                    if isinstance(i, str)
                    and "(" not in i
                    and (limit := skill_limit(i, text))
                    else i
                )
                for i in group["items"]
            ]


# Each of these stays on one line: \W also takes line breaks, and then thousands of blank
# lines freeze the app.
_LEADERSHIP_HEAD = re.compile(
    r"^[^\w\n]*(?:leadership|volunteer(?:ing)?|positions? of responsibility|"
    r"extra-?curricular(?: activities)?)(?: (?:experience|roles?|work))?[^\w\n]*$",
    re.I | re.M,
)
_DISSERTATION = re.compile(
    r"^[^\w\n]*(?:\w+ )?(?:dissertation|thesis)[^\S\n]*:", re.I | re.M
)


_NEXT_TEXT = re.compile(r"\w.*")  # the rest of the next line that says something

# A heading of a section that has no field of its own.
_OTHER_HEAD = re.compile(
    r"^[^\w\n]*((?:(?:selected|professional|key|honou?rs(?: and| &)?)[^\S\n]+)?"
    r"(?:publications?|papers|awards?|prizes|scholarships?|achievements|memberships?|affiliations|"
    r"patents?|conferences?|talks|courses|training|interests|hobbies)"
    r"(?:[^\S\n]*(?:and|&|,)[^\S\n]*[a-z]+)?)[^\w\n]*$",
    re.I | re.M,
)


def _lost_parts(parsed: dict, raw_text: str) -> list[str]:
    """What the text plainly has and the parsed CV has no trace of."""
    out = []
    read = set(re.findall(r"\w+", _plain_text(parsed).casefold()))
    titles = " ".join(s["title"] for s in parsed.get("other_sections") or []).casefold()
    for head in _OTHER_HEAD.finditer(raw_text):
        name = head[1].strip()
        line = _NEXT_TEXT.search(raw_text, head.end())
        under = re.findall(r"\w+", line[0].casefold()) if line else []
        if name.casefold() in titles or not under:
            continue
        if sum(w in read for w in under) < 0.7 * len(under):
            out.append(
                f'Your CV has a section "{name}" that we could not read. It is not used for '
                "scores, CVs or letters."
            )
    dates = {
        tuple(_YEAR.findall(f"{e.get('start')} {e.get('end')}"))
        for section in _ENTRIES
        for e in parsed.get(section) or []
    }
    for line in raw_text.splitlines():  # "Engineer, Acme 2019 - 2021" and no such entry
        span = _YEAR_RANGE.search(line)
        if not span or tuple(_YEAR.findall(span[0])) in dates:
            continue
        rest = re.findall(r"\w{3,}", line.replace(span[0], " ").casefold())
        if any(w not in read for w in rest):
            out.append(
                f'We may have missed this line of your CV: "{line.strip()[:120]}". '
                "Check your CV details."
            )
    if _DISSERTATION.search(raw_text) and not any(
        isinstance(e, dict) and e.get("dissertation")
        for e in parsed.get("education") or []
    ):
        out.append(
            "Your CV names a dissertation that we could not add to your education. "
            "Check your CV details."
        )
    if _LEADERSHIP_HEAD.search(raw_text) and not any(
        isinstance(e, dict) and e.get("kind") == "leadership"
        for e in parsed.get("experience") or []
    ):
        out.append(
            "Your CV has a leadership or volunteer section that we could not tell apart "
            "from your jobs. Check your CV details."
        )
    return out


# ── Combined: file bytes → structured dict ───────────────
_YEAR_RANGE = re.compile(
    r"((?:[A-Za-z]{3,9}\.?\s+)?(?:19|20)\d{2})\s*(?:-|\u2013|\u2014|to)\s*"
    r"((?:[A-Za-z]{3,9}\.?\s+)?(?:19|20)\d{2}|present|current|now)",
    re.I,
)
_YEAR = re.compile(r"\b(?:19|20)\d{2}\b")


def fill_missing_dates(structured: dict, raw_text: str) -> dict:
    """Backstop for dates the LLM dropped: a role whose line in the CV text
    shows "2020 - 2022" keeps those dates on the tailored CV. An education
    entry with one year is a finish year, not a start ("2020--" otherwise).
    Only fills empty fields; never overwrites what the parser found."""
    lines = (raw_text or "").splitlines()

    def line_for(*needles: str) -> str:
        needles = tuple(n.strip().lower() for n in needles if n and n.strip())
        for line in lines:
            low = line.lower()
            if needles and all(n in low for n in needles):
                return line
        return ""

    for exp in structured.get("experience") or []:
        if exp.get("start") or exp.get("end"):
            continue
        m = _YEAR_RANGE.search(line_for(exp.get("title"), exp.get("company")))
        if m:
            exp["start"] = m.group(1)
            exp["end"] = (
                "Present"
                if m.group(2).lower() in ("present", "current", "now")
                else m.group(2)
            )

    for edu in structured.get("education") or []:
        start, end = (edu.get("start") or "").strip(), (edu.get("end") or "").strip()
        if start and not end:
            line = line_for(edu.get("institution")) or line_for(edu.get("degree"))
            if not _YEAR_RANGE.search(line) and len(_YEAR.findall(line)) <= 1:
                edu["start"], edu["end"] = "", start
    return structured


# About 25 pages. Anything longer is cut before it is stored or sent to a model.
MAX_CV_CHARS = 80_000


async def process_cv(
    file_bytes: bytes, extension: str = "pdf", user: dict | None = None
) -> tuple[str, dict]:
    """
    Returns (raw_text, structured_json).
    We store both, raw_text for embedding later, structured for display.
    """
    # Its own process: one heavy file must not stop the app for everyone.
    raw_text = (await run_limited(extract_text, file_bytes, extension))[:MAX_CV_CHARS]
    structured = await parse_cv_with_llm(raw_text, user=user)
    fill_missing_dates(structured, raw_text)
    if not looks_english(raw_text):
        structured["parse_warnings"] = [
            CV_NOT_ENGLISH,
            *structured.get("parse_warnings", []),
        ]
    if wrong := await asyncio.to_thread(cv_truth.unsupported, structured, raw_text):
        structured["parse_warnings"] = structured.get("parse_warnings", []) + wrong
    return raw_text, structured


async def repair_saved_cvs(db) -> int:
    """CVs saved before tidy_cv: a null list in one broke packs and chat until a new upload.
    Section by section: one that would lose any word, also of a key, stays as it is."""
    done = 0
    query = {"cv.structured": {"$type": "object"}}
    async for user in db.users.find(query, {"cv.structured": 1}):
        saved = user["cv"]["structured"]
        fixed = {
            f"cv.structured.{k}": v
            for k, v in tidy_cv(saved).items()
            if v != saved.get(k) and _said(saved.get(k), True) <= _said(v, True)
        }
        if fixed:
            await db.users.update_one({"_id": user["_id"]}, {"$set": fixed})
            done += 1
    return done


async def backfill_project_tech(db) -> int:
    """Projects added from chat were saved with `technologies`, which nothing reads."""
    done = 0
    query = {"cv.structured.projects.technologies": {"$exists": True}}
    async for user in db.users.find(query, {"cv.structured.projects": 1}):
        projects = user["cv"]["structured"]["projects"]
        for project in projects:
            if "technologies" in project:
                project["tech"] = project.pop("technologies")
        await db.users.update_one(
            {"_id": user["_id"]}, {"$set": {"cv.structured.projects": projects}}
        )
        done += 1
    return done
