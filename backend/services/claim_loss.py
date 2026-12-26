"""Which job terms did the claim check cost a pack, and could the CV have backed them?

Pure and read only. `rejected` is the claim check's own report (ats.claim_check.rejected):
for each claim it changed, the original text, the replacement and the reasons.
A term is "lost" when a changed claim had it, the replacement does not, and nothing else the
pack ships carries it (a CV bullet, or a letter line when the master CV has the term).
"""

from __future__ import annotations

from services import keyword_coverage as kc


def lost_terms(
    rejected: list[dict],
    terms: list[str],
    *,
    cv_text: str,
    letter_text: str,
    master_text: str,
) -> dict:
    def shipped(term: str) -> bool:
        return kc.term_in_text(term, cv_text) or (
            kc.term_in_text(term, letter_text) and kc.term_in_text(term, master_text)
        )

    rows, lost = [], {}
    for r in rejected:
        claim, repl = r.get("claim") or "", r.get("replacement") or ""
        gone = [
            t
            for t in terms
            if kc.term_in_text(t, claim)
            and not kc.term_in_text(t, repl)
            and not shipped(t)
        ]
        for t in gone:
            lost.setdefault(
                t,
                {
                    "term": t,
                    "in_master_cv": kc.term_in_text(t, master_text),
                    "outcome": r.get("outcome"),
                    "reason": (r.get("reasons") or [""])[0],
                },
            )
        rows.append({**r, "lost": gone})
    out = list(lost.values())
    return {
        "rows": rows,
        "lost": out,
        # Terms your CV does have: the claim check removed them by rejecting the wording, so a
        # better rewrite could keep them. The others are real gaps, correctly not shipped.
        "recoverable": [x["term"] for x in out if x["in_master_cv"]],
        "real_gaps": [x["term"] for x in out if not x["in_master_cv"]],
    }
