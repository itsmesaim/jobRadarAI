"""
In-memory rate limiting for auth endpoints.

Suitable for single-process deployments. For multi-worker production,
put rate limiting at the reverse proxy (nginx, Cloudflare) as well.
"""

import ipaddress
import time
from collections import defaultdict

from fastapi import HTTPException, Request, status

# route_key -> list of monotonic timestamps
_hits: dict[str, list[float]] = defaultdict(list)

# (max_requests, window_seconds) per route
_LIMITS: dict[str, tuple[int, int]] = {
    "login": (10, 60),
    "register": (5, 60),
    "forgot_password": (5, 300),
    "mfa_verify": (10, 300),  # per IP, the code step of sign-in
    "mfa_user": (6, 300),  # per user, any step that takes a code
    "fetch_url": (10, 60),
    "parse_text": (20, 60),
    "job_chat": (30, 60),
    "cv_upload": (20, 60),
    "cv_preview": (30, 60),
    "prefs_save": (20, 60),  # also the notes tidy-up, which calls the LLM
    "promo_code": (10, 600),  # guessing codes
    "model_request": (3, 3600),  # emails the admin
}

# Prune stale keys every N calls to prevent unbounded memory growth on long-running servers
_PRUNE_EVERY = 500
_prune_counter = 0


def _is_trusted_proxy_peer(host: str) -> bool:
    """True if `host` is the loopback/private address of a local reverse
    proxy (nginx on the same VPS), the only case where forwarding the
    client's own X-Forwarded-For header is safe to trust."""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private


def _client_ip(request: Request) -> str:
    peer = request.client.host if request.client else "unknown"
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded and _is_trusted_proxy_peer(peer):
        # nginx ($proxy_add_x_forwarded_for) APPENDS the address it saw, so only
        # the LAST entry is trustworthy; earlier entries are whatever the client
        # sent, and taking [0] let a client rotate it to dodge the limit.
        # ponytail: assumes exactly one proxy hop (nginx on this VPS); with a CDN
        # in front, skip that many trusted hops from the right instead.
        last = forwarded.split(",")[-1].strip()
        try:
            ipaddress.ip_address(last)
        except ValueError:
            return peer
        return last
    return peer


def _prune_stale_keys(now: float) -> None:
    """Remove keys whose entire hit list has expired - prevents dict growing forever."""
    max_window = max(w for _, w in _LIMITS.values())
    cutoff = now - max_window
    stale = [k for k, hits in _hits.items() if not any(t > cutoff for t in hits)]
    for k in stale:
        del _hits[k]


def enforce_rate_limit(request: Request, route: str, ident: str | None = None) -> None:
    """`ident` (e.g. a user id) replaces the client IP in the key for logged-in routes."""
    global _prune_counter
    max_requests, window_seconds = _LIMITS.get(route, (10, 60))
    key = f"{route}:{ident or _client_ip(request)}"
    now = time.monotonic()
    window_start = now - window_seconds

    _prune_counter += 1
    if _prune_counter >= _PRUNE_EVERY:
        _prune_stale_keys(now)
        _prune_counter = 0

    recent = [t for t in _hits[key] if t > window_start]
    if len(recent) >= max_requests:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please wait and try again.",
        )
    recent.append(now)
    _hits[key] = recent
