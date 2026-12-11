"""What the tailored CV PDF prints: no empty headings, no lost or dangling dates."""

from services.cv_latex_boilerplate import _drop_empty_sections, personalize_boilerplate
from services.cv_parser import fill_missing_dates

RAW = """Jordan Quill
Marketing Data Analyst, Imaginary Retail Ltd, Dublin (2022 - present)
Junior Analyst, Pretend Insights, Cork (2020 - 2022)
BA Business and Economics, Made-Up University, 2020
"""


def _structured():
    return {
        "name": "Jordan Quill",
        "experience": [
            {
                "title": "Marketing Data Analyst",
                "company": "Imaginary Retail Ltd",
                "start": "2022",
                "end": "present",
                "bullets": ["Built dashboards"],
            },
            {
                "title": "Junior Analyst",
                "company": "Pretend Insights",
                "start": None,
                "end": None,
                "bullets": ["Cleaned CRM exports"],
            },
        ],
        "education": [
            {
                "degree": "BA Business and Economics",
                "institution": "Made-Up University",
                "start": "2020",
                "end": "",
            }
        ],
        "projects": [],
        "skills": [],
    }


def test_dropped_role_dates_come_back_from_cv_text():
    s = fill_missing_dates(_structured(), RAW)
    junior = s["experience"][1]
    assert (junior["start"], junior["end"]) == ("2020", "2022")


def test_parser_dates_are_never_overwritten():
    s = fill_missing_dates(_structured(), RAW)
    assert (s["experience"][0]["start"], s["experience"][0]["end"]) == (
        "2022",
        "present",
    )


def test_single_education_year_is_a_finish_year():
    edu = fill_missing_dates(_structured(), RAW)["education"][0]
    assert (edu["start"], edu["end"]) == ("", "2020")


def test_education_range_is_kept():
    s = _structured()
    s["education"][0].update(start="2016", end="")
    raw = RAW.replace("Made-Up University, 2020", "Made-Up University, 2016 - 2020")
    edu = fill_missing_dates(s, raw)["education"][0]
    assert edu["start"] == "2016"  # a real range on the line: leave it alone


def test_pdf_has_no_empty_heading_or_dangling_dash():
    s = fill_missing_dates(_structured(), RAW)
    tex = personalize_boilerplate({"cv": {"structured": s}}, projects_override="")
    assert "Key Projects" not in tex
    assert "2020--\\\\" not in tex and "\\hfill 2020\\\\" in tex
    assert "\\hfill 2020--2022" in tex


def test_drop_empty_sections_keeps_filled_ones():
    tex = (
        "\\section{A}\n\nreal text\n\\section{B}\n\n% nothing\n\n"
        "\\section{C}\nmore\n\\end{document}"
    )
    out = _drop_empty_sections(tex)
    assert "\\section{A}" in out and "\\section{C}" in out and "\\section{B}" not in out
