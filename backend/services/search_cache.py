"""Shared job-search cache.

Same source + search term + location is fetched from the paid API once, then
reused for every user until it is older than the caller's max age. Only
successful responses are stored, so a quota error is never replayed as "no jobs".
Concurrent callers for one key share a single in-flight fetch.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timedelta, timezone

from database import get_database

log = logging.getLogger(__name__)

AUTO_MAX_AGE = 6 * 3600  # scheduled runs: twice a day, reuse within the window
MANUAL_MAX_AGE = 3600  # a user pressing Search wants fresh-ish results
KEEP_SECONDS = 24 * 3600  # mongo drops entries after this

stats = {"hits": 0, "misses": 0}
_inflight: dict[str, asyncio.Task] = {}
_index_ready = False


def _norm(part) -> str:
    return re.sub(r"\s+", " ", str(part or "")).strip().lower()


def make_key(source: str, parts: tuple) -> str:
    return "|".join([source, *(_norm(p) for p in parts)])


async def _ensure_index(db) -> None:
    global _index_ready
    if not _index_ready:
        await db.search_cache.create_index(
            "fetched_at", expireAfterSeconds=KEEP_SECONDS
        )
        _index_ready = True


async def _lookup(key: str, max_age: int):
    try:
        db = get_database()
        await _ensure_index(db)
        doc = await db.search_cache.find_one({"_id": key})
        if doc:
            at = doc["fetched_at"]
            if at.tzinfo is None:
                at = at.replace(tzinfo=timezone.utc)
            if datetime.now(timezone.utc) - at <= timedelta(seconds=max_age):
                return doc["data"]
    except Exception:
        log.warning("search cache read failed", exc_info=True)
    return None


async def _run(key: str, fetch):
    try:
        data = await fetch()
        try:
            await get_database().search_cache.replace_one(
                {"_id": key},
                {"_id": key, "data": data, "fetched_at": datetime.now(timezone.utc)},
                upsert=True,
            )
        except Exception:
            log.warning("search cache write failed", exc_info=True)
        return data
    finally:
        _inflight.pop(key, None)


async def cached_fetch(source: str, parts: tuple, fetch, max_age: int):
    """Return the cached response for (source, *parts) or call `fetch()` once."""
    key = make_key(source, parts)
    data = await _lookup(key, max_age)
    if data is not None:
        stats["hits"] += 1
        return data
    task = _inflight.get(key)
    if task is None:
        stats["misses"] += 1
        task = _inflight[key] = asyncio.ensure_future(_run(key, fetch))
    return await task
