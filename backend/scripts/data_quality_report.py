"""How good is the stored job text, per source? Read only: it never writes.

    cd backend
    uv run python scripts/data_quality_report.py
    uv run python scripts/data_quality_report.py --days 30    # only jobs pulled in the last 30 days

Prints counts and percentages only: no job text, titles, companies, URLs, emails or ids.
Uses find/aggregate on `jobs` and nothing else, so it is safe on the live database.

What the lines mean:
- snippet only   the page or full text was never fetched, so only the short teaser is stored
- too thin       fails the app's own "is this a real JD" check (services/jd_text.py)
- html tags / entities / script or css / bad encoding / block page
                 signs that the stored text is not clean job text. Heuristics: expect a few
                 false hits (a web job may mention "<div>").
- duplicates     extra copies held by the SAME user (the first copy is not counted)
- embeddings     missing is normal for a job that was never scored; look at the "scored" line.
                 More than one vector size means the embedding model changed.
"""

import argparse
import asyncio
import hashlib
import os
import re
import statistics
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from database import (  # noqa: E402
    close_mongo_connection,
    connect_to_mongo,
    get_database,
)
from services.jd_text import is_incomplete_jd  # noqa: E402

# Anything else is printed as "other", so an odd stored value cannot leak into the output.
SOURCES = "jooble jsearch greenhouse lever ashby manual jobsapi-indeed linkedin".split()
BUCKETS = (200, 1000, 3000, 6000, 8000)

BROKEN = {
    "html tags": re.compile(
        r"</?(?:p|div|span|br|li|ul|ol|a|strong|b|em|h[1-6]|table|tr|td|script|style|img)\b[^>]*>",
        re.I,
    ),
    "html entities": re.compile(
        r"&(?:lt|gt|amp|quot|nbsp|rsquo|#\d+|#x[0-9a-f]+);", re.I
    ),
    "script or css": re.compile(
        r"\bfunction\s*\([\w\s,$]*\)\s*\{|\bwindow\.\w+\s*=|\bdocument\.\w+\(|dataLayer"
        r"|\"@context\"|@media\b[^{]{0,80}\{|\{\s*(?:display|margin|padding|color|font-family)\s*:"
    ),
    "bad encoding": re.compile(r"\ufffd|Ã[\u0080-\u00bf]|â€|Â[\u00a0-\u00bf]"),
    "block page": re.compile(
        r"enable javascript|verify you are (?:a )?human|are you a robot|checking your browser"
        r"|just a moment\.\.\.|access denied|unusual traffic",
        re.I,
    ),
}
FIELDS = ("title", "company", "location", "url", "salary_text", "posted_at")


def text_of(value) -> str:
    return value if isinstance(value, str) else ""


def is_snippet_only(source: str, full: str, snippet: str) -> bool:
    """Jooble falls back to its own teaser when the page fetch fails, so there the text starts
    with the snippet at any length. Other sources build the snippet FROM the text, so only a
    text no longer than the 400-character snippet says anything."""
    full, snippet = full.strip(), snippet.strip()
    if not full:
        return bool(snippet)
    if source == "jooble":
        return bool(snippet) and full.startswith(snippet)
    return len(full) <= 400


class Stats:
    def __init__(self) -> None:
        self.n = 0
        self.lengths: list[int] = []
        self.flags: Counter = Counter()
        self.missing: Counter = Counter()
        self.dims: Counter = Counter()
        self.emb: Counter = Counter()
        self.seen: dict[str, set] = defaultdict(set)
        self.dupes: Counter = Counter()

    def _dupe(self, kind: str, user, key) -> None:
        if not key:
            return
        pair = (user, key)
        if pair in self.seen[kind]:
            self.dupes[kind] += 1
        self.seen[kind].add(pair)

    def add(self, job: dict, source: str) -> None:
        self.n += 1
        full, snippet = text_of(job.get("full_text")), text_of(job.get("snippet"))
        self.lengths.append(len(full))
        self.flags["snippet only"] += is_snippet_only(source, full, snippet)
        self.flags["too thin"] += is_incomplete_jd(full)
        hits = [name for name, rx in BROKEN.items() if rx.search(full)]
        self.flags.update(hits)
        self.flags["any of these"] += bool(hits)
        self.flags["no line breaks (over 1000 chars)"] += (
            len(full) > 1000 and "\n" not in full
        )
        for f in FIELDS:
            value = job.get(f)
            if (
                value is None
                or not str(value).strip()
                or (f == "title" and value == "Unknown Role")
            ):
                self.missing[f] += 1

        user = job.get("crawled_by")
        url = text_of(job.get("url")).strip()
        self._dupe("same URL", user, url and job.get("url_hash"))
        self._dupe("same title, company, city", user, job.get("content_fingerprint"))
        body = re.sub(r"\W+", " ", full).strip().lower()
        self._dupe(
            "same text",
            user,
            len(body) >= 200 and hashlib.sha256(body.encode()).digest(),
        )

        dim, chunk_dim = job.get("emb_dim") or 0, job.get("chunk_dim") or 0
        self.emb["job vector missing"] += not dim
        self.emb["text pieces missing"] += not job.get("chunks")
        if job.get("scored"):
            self.emb["scored"] += 1
            self.emb["scored, job vector missing"] += not dim
            self.emb["scored, text pieces missing"] += not job.get("chunks")
        for d in {dim, chunk_dim} - {0}:
            self.dims[d] += 1


def pct(n: int, total: int) -> str:
    return f"{n} ({100 * n / total:.0f}%)" if total else str(n)


def print_stats(name: str, s: Stats) -> None:
    n, ls = s.n, sorted(s.lengths)
    print(f"\n== {name}: {n} jobs ==")
    print(
        f"  text length    min {ls[0]}, p10 {ls[n // 10]}, median {statistics.median(ls):.0f}, "
        f"p90 {ls[min(n - 1, n * 9 // 10)]}, max {ls[-1]}"
    )
    counts, low = [], 0
    for high in BUCKETS:
        counts.append(f"{low}-{high - 1}: {sum(low <= x < high for x in ls)}")
        low = high
    counts.append(f"{low}+: {sum(x >= low for x in ls)}")
    print(f"  length bands   {', '.join(counts)}")
    # Many jobs at one exact long length is a cut-off, not a coincidence.
    top, times = (Counter(x for x in ls if x >= 3000).most_common(1) or [(0, 0)])[0]
    if times >= 3:
        print(f"  likely cut off {pct(times, n)} are exactly {top} characters")
    for key in ("snippet only", "too thin", "no line breaks (over 1000 chars)"):
        print(f"  {key:33} {pct(s.flags[key], n)}")
    print(f"  broken text    any: {pct(s.flags['any of these'], n)}")
    for key in BROKEN:
        if s.flags[key]:
            print(f"    {key:31} {pct(s.flags[key], n)}")
    print("  duplicates (extra copies, same user)")
    for key in ("same URL", "same title, company, city", "same text"):
        print(f"    {key:31} {pct(s.dupes[key], n)}")
    print("  missing fields")
    for key in FIELDS:
        print(f"    {key:31} {pct(s.missing[key], n)}")
    print("  embeddings")
    for key in ("job vector missing", "text pieces missing"):
        print(f"    {key:31} {pct(s.emb[key], n)}")
    scored = s.emb["scored"]
    print(f"    {'scored jobs':31} {scored}")
    for key in ("scored, job vector missing", "scored, text pieces missing"):
        print(f"    {key:31} {pct(s.emb[key], scored)}")
    sizes = ", ".join(f"{d}: {c}" for d, c in s.dims.most_common())
    print(f"    {'vector sizes (jobs)':31} {sizes or 'none'}")


def pipeline(days: int | None) -> list[dict]:
    """Vectors stay in Mongo: only their sizes come back."""

    def size(expr):
        return {"$cond": [{"$isArray": expr}, {"$size": expr}, 0]}

    first_vec = {
        "$let": {
            "vars": {
                "c": {
                    "$cond": [
                        {"$isArray": "$jd_chunks"},
                        {"$arrayElemAt": ["$jd_chunks", 0]},
                        None,
                    ]
                }
            },
            "in": "$$c.embedding",
        }
    }
    match = (
        {"crawled_at": {"$gte": datetime.now(timezone.utc) - timedelta(days=days)}}
        if days
        else {}
    )
    keep = dict.fromkeys(
        (*FIELDS, "source", "full_text", "snippet", "crawled_by", "url_hash"), 1
    )
    return [
        {"$match": match},
        {
            "$project": {
                "_id": 0,
                **keep,
                "content_fingerprint": 1,
                "emb_dim": size("$jd_embedding"),
                "chunks": size("$jd_chunks"),
                "chunk_dim": size(first_vec),
                "scored": {
                    "$gt": [
                        {"$size": {"$objectToArray": {"$ifNull": ["$ratings", {}]}}},
                        0,
                    ]
                },
            }
        },
    ]


async def main(days: int | None) -> dict[str, Stats]:
    await connect_to_mongo()
    stats: dict[str, Stats] = defaultdict(Stats)
    total = Stats()
    try:
        async for job in get_database().jobs.aggregate(pipeline(days), batchSize=200):
            source = job.get("source")
            source = source if source in SOURCES else "other"
            stats[source].add(job, source)
            total.add(job, source)
    finally:
        await close_mongo_connection()
    print(f"Job data quality, {'last %d days' % days if days else 'all jobs'}")
    if not total.n:
        print("no jobs found")
        return stats
    for name, s in sorted(stats.items(), key=lambda kv: -kv[1].n):
        print_stats(name, s)
    print_stats("ALL SOURCES (duplicates also counted across sources)", total)
    return stats


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, help="only jobs pulled in the last N days")
    asyncio.run(main(ap.parse_args().days))
