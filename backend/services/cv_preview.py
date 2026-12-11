"""CV template catalog and preview images for Settings.

The preview renders the user's OWN master CV (or made-up sample data when they have none)
in the chosen built-in style, with the section choices they made. Page 1 only, as a PNG.
Nothing is saved and no model is called.
"""

from __future__ import annotations

import hashlib
from collections import OrderedDict

from services import cv_latex_boilerplate as bp
from services.pdf_compile import compile_tex_to_pdf

# Built-in templates offered in Settings. All are single column, real text, standard
# section headings, one font: what an applicant tracking system reads without trouble.
TEMPLATES = [
    {
        "id": "slate",
        "label": "Slate",
        "font": "Sans-serif",
        "blurb": "Clean sans-serif with a slate accent. The default.",
    },
    {
        "id": "classic",
        "label": "Classic",
        "font": "Serif",
        "blurb": "Traditional serif, black and white, balanced spacing.",
    },
    {
        "id": "compact",
        "label": "Compact",
        "font": "Serif",
        "blurb": "Tighter margins to keep long CVs on one page.",
    },
]
BUILT_IN_IDS = (
    "slate",
    "classic",
    "compact",
    "technical",
)  # "technical" stays valid for existing users

SAMPLE_STRUCTURED = {
    "name": "Alex Sample",
    "email": "alex@example.com",
    "phone": "+353 1 000 0000",
    "location": "Dublin, Ireland",
    "links": {
        "linkedin": "https://linkedin.com/in/alex-sample",
        "github": "https://github.com/alexsample",
    },
    "summary": "Backend developer with five years building billing and data services in Python and PostgreSQL.",
    "experience": [
        {
            "title": "Backend Developer",
            "company": "Example Labs",
            "start": "2022",
            "end": "Present",
            "bullets": [
                "Rebuilt the invoicing service, cutting the nightly run from 4 hours to 35 minutes",
                "Added line item validation, which reduced billing errors reported by support by 40%",
                "Containerised services with Docker for 12 internal teams",
            ],
        },
        {
            "title": "Junior Developer",
            "company": "Sample Systems",
            "start": "2020",
            "end": "2022",
            "bullets": [
                "Maintained Python ETL jobs feeding 3 dashboards",
                "Wrote unit tests that raised coverage to 80%",
            ],
        },
    ],
    "projects": [
        {
            "name": "Invoice Tracker",
            "bullets": [
                "Built a small invoicing app with FastAPI and PostgreSQL",
                "Added CSV export and email reminders",
            ],
        }
    ],
    "education": [
        {
            "degree": "BSc Computing",
            "institution": "Sample University",
            "start": "2016",
            "end": "2020",
        }
    ],
    "skills": [
        {"category": "Backend", "items": ["Python", "FastAPI", "PostgreSQL"]},
        {"category": "Tools", "items": ["Docker", "pytest", "GitHub Actions"]},
    ],
}

_CACHE: OrderedDict[str, bytes] = OrderedDict()
_CACHE_MAX = 48


def preview_user(user: dict, preset: str) -> tuple[dict, bool]:
    """(user dict to render, uses_sample). `preset` is a built-in id or "custom"."""
    structured = (user.get("cv") or {}).get("structured") or {}
    sample = not (structured.get("experience") or structured.get("summary"))
    u = {
        **user,
        "cv": {
            **(user.get("cv") or {}),
            "structured": SAMPLE_STRUCTURED if sample else structured,
        },
    }
    if preset == "custom":
        stored = (user.get("cv_latex_template") or "").strip()
        if not stored:
            raise ValueError("No custom template saved.")
        # Same validator as upload and as the PDF build. Refuse here instead of the build's
        # silent fall-back to a built-in, so the user is told why.
        from services.latex_template_safe import sanitize_and_validate_latex

        try:
            sanitize_and_validate_latex(stored)
        except ValueError as exc:
            raise ValueError(f"Your saved template cannot be previewed: {exc}") from exc
    else:
        if preset not in BUILT_IN_IDS:
            raise ValueError("Unknown template.")
        u["cv_template_preset"] = preset
        u["cv_latex_template"] = (
            ""  # a saved custom template must not hide a built-in preview
        )
    return u, sample


def render_preview(user: dict, preset: str, dpi: int = 110) -> tuple[bytes, bool]:
    """PNG of page 1 and whether sample data was used."""
    u, sample = preview_user(user, preset)
    tex = bp.personalize_boilerplate(u)
    key = hashlib.sha256(f"{user.get('_id')}\n{dpi}\n{tex}".encode()).hexdigest()
    if key in _CACHE:
        _CACHE.move_to_end(key)
        return _CACHE[key], sample
    pdf, _pages = compile_tex_to_pdf(tex)
    import fitz  # PyMuPDF, already a dependency of the PDF compile step

    with fitz.open(stream=pdf, filetype="pdf") as doc:
        png = doc[0].get_pixmap(dpi=dpi).tobytes("png")
    _CACHE[key] = png
    while len(_CACHE) > _CACHE_MAX:
        _CACHE.popitem(last=False)
    return png, sample
