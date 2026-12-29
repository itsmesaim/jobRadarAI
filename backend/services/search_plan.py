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


def place_limit(max_stored: int | None, stored: int, places_left: int) -> int | None:
    """The stored count the primary role may reach at this location: an even share of
    what the run's cap still allows, and at least one, so no location is left out.
    ponytail: with more locations than the cap, the run stores a few over it."""
    if max_stored is None or max_stored <= 0:
        return max_stored
    return stored + max(1, -(-(max_stored - stored) // max(1, places_left)))
