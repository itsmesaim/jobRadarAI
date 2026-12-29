"""The compile jail has no network, so every TeX file a template needs must already be in the
cache. The 11pt letters failed in production because only a 10pt document was ever warmed.
"""

import re


from services import cv_latex_boilerplate as tpl
from services import pdf_compile

LETTER_ONLY = "11pt"


def _constants():
    return {
        n: v
        for n, v in vars(tpl).items()
        if "LATEX" in n and isinstance(v, str) and "\\documentclass" in v
    }


def _setup_lines(tex):
    return {
        line.strip()
        for line in tex.splitlines()
        if line.startswith(("\\documentclass", "\\usepackage", "\\IfFontExistsTF"))
    }


def test_warm_documents_cover_every_template_constant():
    warm = "\n".join(t for _n, t in tpl.warm_documents())
    for name, const in _constants().items():
        missing = _setup_lines(const) - _setup_lines(warm)
        assert not missing, f"{name} needs files the warm-up never requests: {missing}"


def test_warm_documents_include_both_letter_sizes():
    texts = [t for _n, t in tpl.warm_documents()]
    assert any("11pt" in t for t in texts) and any("10pt" in t for t in texts)


def test_warm_sample_contains_every_shape():
    warm = "\n".join(t for _n, t in tpl.warm_documents())
    assert "\\textbf{" in warm and "\\textit{" in warm
    assert re.search(r"\\textbf\{\\textit\{", warm)  # bold italic
    for ch in "Zoë Müller São Paulo Łódź Åsa François €£•":
        if not ch.isspace():
            assert ch in warm, ch
    for raw, escaped in tpl._LATEX_SPECIALS.items():
        assert escaped in warm, f"special {raw!r} never reaches the compiler"


def test_selfcheck_compiles_the_11pt_cover_letter(monkeypatch):
    seen = []
    monkeypatch.setattr(
        pdf_compile, "_compile", lambda tex, t: seen.append(tex) or (b"", 1)
    )
    assert pdf_compile.sandbox_selfcheck() == {"ok": True, "error": ""}
    assert any("11pt" in t and "Dear Hiring Team" in t for t in seen)


def test_selfcheck_names_the_failing_template(monkeypatch):
    def fake(tex, timeout):
        if "Dear Hiring Team" in tex:
            raise pdf_compile.PdfCompileError("failed to download size11.clo")
        return b"", 1

    monkeypatch.setattr(pdf_compile, "_compile", fake)
    out = pdf_compile.sandbox_selfcheck()
    assert out["ok"] is False
    assert "COVER_LETTER" in out["error"] and "size11.clo" in out["error"]


def test_warm_documents_fetch_what_a_plain_users_template_needs():
    """A custom template that is just article.cls uses fonts no built-in template loads."""
    warm = "\n".join(t for _n, t in tpl.warm_documents())
    for size in (10, 11, 12):
        assert f"\\documentclass[{size}pt]{{article}}" in warm
