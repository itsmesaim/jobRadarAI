"""Per-provider minimum gap between model calls, and Retry-After on a 429.

Admin sets `min_interval_ms` per provider (ai_providers collection, default 0 = off). Calls to that
provider are spaced at least that far apart. Only the START of a call is spaced: nothing is held
while a call runs, so one long answer never blocks other users.

In memory, one process (same as the rest of the app). The client library's own inner retries
and the Admin Test button do not go through this.
"""

import asyncio
import re
import time

from database import get_database

MAX_INTERVAL_MS = 10_000
MAX_RETRY_AFTER_S = 30.0

_next_slot: dict[str, float] = {}
_lock = (
    asyncio.Lock()
)  # guards the slot table only, never held while sleeping or calling


async def get_interval_ms(provider: str) -> int:
    try:
        doc = (
            await get_database().ai_providers.find_one(
                {"provider": provider}, {"min_interval_ms": 1}
            )
            or {}
        )
        return max(0, min(MAX_INTERVAL_MS, int(doc.get("min_interval_ms") or 0)))
    except Exception:  # a settings read must never break a model call
        return 0


async def set_interval_ms(provider: str, ms: int) -> int:
    ms = int(ms)
    if not 0 <= ms <= MAX_INTERVAL_MS:
        raise ValueError(f"Use 0 to {MAX_INTERVAL_MS} milliseconds (0 = off).")
    await get_database().ai_providers.update_one(
        {"provider": provider}, {"$set": {"min_interval_ms": ms}}, upsert=True
    )
    return ms


async def wait_turn(provider: str) -> None:
    """Return when this call may start. No-op when the provider has no interval."""
    if not provider:
        return
    ms = await get_interval_ms(provider)
    if ms <= 0:
        return
    async with _lock:
        now = time.monotonic()
        slot = max(now, _next_slot.get(provider, 0.0))
        _next_slot[provider] = slot + ms / 1000
    if slot > now:
        await asyncio.sleep(slot - now)


def retry_after_s(e: BaseException) -> float | None:
    """Seconds the provider asked us to wait (Retry-After header, seconds form), else None."""
    headers = getattr(getattr(e, "response", None), "headers", None) or {}
    raw = headers.get("retry-after") or headers.get("Retry-After")
    if raw is None:
        return None
    m = re.match(r"\s*(\d+(?:\.\d+)?)\s*$", str(raw))
    return float(m.group(1)) if m else None  # HTTP-date form is ignored


async def back_off(provider: str, seconds: float) -> None:
    """Everyone on this provider waits, not just the caller that got the 429."""
    async with _lock:
        _next_slot[provider] = max(
            _next_slot.get(provider, 0.0), time.monotonic() + seconds
        )
    await asyncio.sleep(seconds)
