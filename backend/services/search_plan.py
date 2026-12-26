"""Which calls a search run makes to a metered job source.

The primary role is searched in EVERY active location first, so no country is ever skipped.
Other roles and skills then get `extra_calls_per_source` more real calls in the run. A cached
answer costs no call, so it is never held back by either limit.
"""

from config import settings


class ExtraCallsUsed(Exception):
    """This run's extra calls are spent. Not an error for the user; later cached pairs still run."""


class MonthlyCapReached(Exception):
    """The month's call budget for this source is spent. Not an error for the user."""


class ExtraBudget:
    def __init__(self, limit: int | None = None) -> None:
        self.left = max(0, settings.extra_calls_per_source if limit is None else limit)

    def take(self) -> None:
        if self.left <= 0:
            raise ExtraCallsUsed()
        self.left -= 1


def is_extra(term: str, terms: list[str]) -> bool:
    """Every term after the first (the primary role) is an extra."""
    return bool(terms) and term != terms[0]
