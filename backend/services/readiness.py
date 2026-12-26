"""Is a profile complete enough to search? The old rule and the new one, side by side.

Old: CV, role, one active country, level, nationality, and a free-text "visa status".
New: the same, but instead of "visa status" every active country (Remote has no work
rights) must have its sponsorship answered. Mirrors frontend `utils/profileCompleteness.ts`.
Used by `scripts/ready_rule_report.py` to say who the change would affect before it ships.
"""

from __future__ import annotations

from services.countries import canonical_country
from services.markets import markets_of


def _real(user: dict) -> list[dict]:
    """Cards about a real country. A saved "Panvel" is ignored, never a reason to block."""
    return [m for m in markets_of(user) if canonical_country(m.get("country", ""))]


def _common(user: dict) -> list[str]:
    gaps = []
    if not user.get("cv"):
        gaps.append("cv")
    if not str(user.get("primary_role") or "").strip():
        gaps.append("primary_role")
    if not any(m.get("active") for m in _real(user)):
        gaps.append("markets")
    if not user.get("experience_level", "mid"):
        gaps.append("experience_level")
    if not str(user.get("nationality") or "").strip():
        gaps.append("nationality")
    return gaps


def gaps_old(user: dict) -> list[str]:
    gaps = _common(user)
    if not str(user.get("visa_status") or "").strip():
        gaps.append("visa_status")
    return gaps


def unanswered_countries(user: dict) -> list[str]:
    return [
        m["country"]
        for m in _real(user)
        if m.get("active") and m["country"] != "Remote" and not m.get("sponsorship")
    ]


def gaps_new(user: dict) -> list[str]:
    return _common(user) + [f"sponsorship:{c}" for c in unanswered_countries(user)]


def newly_not_ready(user: dict) -> list[str]:
    """Empty unless the user passes the old rule and fails the new one. Then the reasons."""
    return [] if gaps_old(user) else gaps_new(user)
