"""Validate user-uploaded LaTeX CV templates (injection / shell-escape guard)."""

from __future__ import annotations

import re

_MAX_TEX_BYTES = 200_000

# Patterns that enable file/shell escape or arbitrary reads in TeX engines.
_FORBIDDEN = [
    re.compile(p, re.I)
    for p in (
        r"\\write\s*18",
        r"\\immediate",
        r"\\openout",
        r"\\openin",
        r"\\input\s*\{\s*\|",
        r"\\usepackage\s*\{[^}]*shellesc",
        r"\\catcode",
        r"\\special\s*\{",
        r"\\directlua",
        r"\\luaexec",
        r"\\ReadStream",
        r"\\csname\s*write",
        r"\\filename@parse",
        r"\\include\s*\{\s*\|",
        # File reads: Tectonic happily reads absolute paths (verified with
        # \input{/abs/path} landing in the PDF), which would leak backend/.env.
        # An uploaded template is a single file, so it never needs to read others.
        r"\\[@a-z_:]*input",  # \input, \@input, \InputIfFileExists, \file_input:n, \lstinputlisting
        r"\\include",  # \include, \includeonly, \includegraphics (single file: no assets)
        r"\\xetex(pdf|pic)file",  # XeTeX direct file embeds
        r"\\verbatiminput",
        r"\\[@a-z]*openin",
        r"\{\s*(/|\.\.)",  # absolute / parent paths, e.g. \usepackage{/etc/x}
        # Other file readers. Verified with Tectonic: \filesize and
        # \mdfivesum file{\string/abs/path} print a server file's size/hash.
        r"\\(pdf)?(file(dump|size|moddate)|mdfivesum)",
        r"\\catchfile",  # catchfile package: \CatchFileDef\x{path}{}
        r"\\(sub)?import\b",  # import package: \import{dir}{file}
        r"\\(input|include)from",
        r"\\read",  # \read, \readline
        r"\\file_",  # expl3 file API: \file_get:nnN, \file_input:n ...
        r"\\ior_",  # expl3 read streams
        r"from_file",  # expl3 \tl_set_from_file:Nnn etc.
        r"\\ExplSyntaxOn",
        r"\\string",  # builds a path from tokens, e.g. {\string/etc/x}
        r"\\detokenize",
        # Ways to spell any of the above without writing it literally.
        r"\^\^",  # ^^5c = backslash
        r"\\csname",
        r"\\scantokens",
        # Macros that build a command from its name, e.g. \@nameuse{openin}.
        r"\\(@nameuse|@namedef|usename|csuse|csdef|cslet|letcs|csletcs|expandargs|use:c)",
        # \begin{x} runs \x: only a plain literal name, and never a file command.
        r"\\(begin|end)(?![a-z@])(?!\s{0,200}\{\s{0,200}[a-z0-9]+\*?\s{0,200}\})",
        r"\\(begin|end)\s{0,200}\{\s{0,200}([a-z]{0,40}input|include[a-z]*|openin|openout|read|readline|write)\*?\s*\}",
        # Endless loops: plain TeX's \loop, and a command that calls itself. Not every loop
        # can be seen here; pdf_compile's time limit and custom-template slots cover those.
        r"\\(loop|repeat)(?![a-z@])",
        # Every repeat is bounded: an open one reads the rest of the file from each \def.
        r"\\[egx]?def\s{0,20}(\\[a-z@]{1,60})(?![a-z@])[^{}]{0,200}\{[^{}]{0,5000}\1(?![a-z@])",
        r"\\(re)?newcommand\*?\s{0,20}(?:\{\s{0,20})?(\\[a-z@]{1,60})(?![a-z@])\s{0,20}(?:\}\s{0,20})?"
        r"(?:\[[^\[\]]{0,200}\]\s{0,20}){0,4}\{[^{}]{0,5000}\2(?![a-z@])",
        r"\\lowercase",
        r"\\uppercase",
    )
]
# ponytail: blocklist, not a sandbox. Upgrade path if templates matter more:
# run Tectonic in a container/namespace with only its temp dir readable.

_REQUIRED_ANY = (
    "NAME_PLACEHOLDER",
    "{{{SUMMARY_PLACEHOLDER}}}",
    "{{{EXPERIENCE_PLACEHOLDER}}}",
)


def sanitize_and_validate_latex(raw: str | bytes) -> str:
    if isinstance(raw, bytes):
        if len(raw) > _MAX_TEX_BYTES:
            raise ValueError("Template too large (max 200KB).")
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("Template must be UTF-8 text (.tex).") from exc
    else:
        text = raw
    text = text.replace("\x00", "")
    if len(text.encode("utf-8")) > _MAX_TEX_BYTES:
        raise ValueError("Template too large (max 200KB).")
    if "\\documentclass" not in text:
        raise ValueError("Template must include \\documentclass.")
    if "\\begin{document}" not in text or "\\end{document}" not in text:
        raise ValueError("Template must include \\begin{document} ... \\end{document}.")
    # Strip TeX comments before scanning for escapes (sample docs mention \\write18).
    code_only = re.sub(r"(?<!\\)%[^\n]*", "", text)
    for pat in _FORBIDDEN:
        if pat.search(code_only):
            raise ValueError(
                "Template contains a disallowed TeX command (shell/file escape). "
                "Remove \\write18, \\input{|...}, \\openout, \\directlua, etc."
            )
    missing = [tok for tok in _REQUIRED_ANY if tok not in text]
    if missing:
        raise ValueError(
            "Template is missing required placeholders: "
            + ", ".join(missing)
            + ". Download the sample .tex for the full list."
        )
    return text
