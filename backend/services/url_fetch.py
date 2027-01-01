"""
Server-side URL fetch for manual JD paste - replaces client-side allorigins.win.

Blocks SSRF targets (private IPs, localhost, metadata hosts).
"""

import asyncio
import ipaddress
import re

from config import settings
import socket
from html.parser import HTMLParser
from urllib.parse import urlparse

import httpcore
import httpx

from fastapi import HTTPException, status

from services.jd_text import JD_PROMPT_CHARS

_MAX_BYTES = 512_000
_TIMEOUT = 12.0
_MAX_TEXT = JD_PROMPT_CHARS  # characters of page text kept: what the AI steps read

_BLOCKED_HOSTNAMES = frozenset(
    {
        "localhost",
        "metadata.google.internal",
        "metadata.google",
        "169.254.169.254",
    }
)


class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self._skip_depth = 0
        self._parts: list[str] = []
        self._title: str | None = None
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "nav", "footer", "header"):
            self._skip_depth += 1
        elif tag == "title":
            self._in_title = True

    def handle_endtag(self, tag):
        if tag in ("script", "style", "nav", "footer", "header") and self._skip_depth:
            self._skip_depth -= 1
        elif tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._skip_depth:
            return
        if self._in_title:
            self._title = (self._title or "") + data
        else:
            self._parts.append(data)

    @property
    def text(self) -> str:
        return re.sub(r"\s+", " ", " ".join(self._parts)).strip()

    @property
    def title(self) -> str:
        return (self._title or "").strip()


def _hostname_blocked(hostname: str) -> bool:
    host = hostname.lower().rstrip(".")
    if host in _BLOCKED_HOSTNAMES:
        return True
    if host.endswith(".localhost") or host.endswith(".local"):
        return True
    return False


def _ip_blocked(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return bool(
        not ip.is_global  # also 100.64.0.0/10 (carrier NAT, some cloud metadata)
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
    )


def _resolve_host_ips(
    hostname: str,
) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    try:
        infos = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not resolve URL hostname.",
        ) from exc

    ips: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    for info in infos:
        try:
            ips.append(ipaddress.ip_address(info[4][0]))
        except ValueError:
            continue
    if not ips:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not resolve URL hostname.",
        )
    return ips


def validate_fetch_url(url: str) -> str:
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only http and https URLs are allowed.",
        )
    hostname = parsed.hostname
    if not hostname:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid URL.",
        )
    if _hostname_blocked(hostname):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="URL hostname is not allowed.",
        )
    _public_ips(hostname)
    return url.strip()


def _public_ips(hostname: str) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    ips = _resolve_host_ips(hostname)
    if any(_ip_blocked(ip) for ip in ips):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="URL points to a private or reserved address.",
        )
    return ips


class _PublicOnlyBackend(httpcore.AsyncNetworkBackend):
    """Resolves at connect time and dials the address it just checked, so a name that
    changes its answer after validate_fetch_url (DNS rebinding) gets nowhere. TLS still
    verifies the certificate against the hostname."""

    def __init__(self, inner: httpcore.AsyncNetworkBackend):
        self._inner = inner

    async def connect_tcp(self, host, port, timeout=None, **kwargs):
        ips = await asyncio.to_thread(_public_ips, host)
        for n, ip in enumerate(ips, 1):
            try:
                return await self._inner.connect_tcp(str(ip), port, timeout, **kwargs)
            except (httpcore.ConnectError, httpcore.ConnectTimeout):
                if n == len(ips):
                    raise

    async def connect_unix_socket(self, *args, **kwargs):
        raise httpcore.ConnectError("unix sockets are not allowed")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


def _guard(client: httpx.AsyncClient) -> None:
    """Put the connect-time check on this client. A test's MockTransport has no pool
    and never opens a socket.
    ponytail: private httpx/httpcore attributes (versions locked in uv.lock; the
    rebinding tests fail if they move). A proxy from the environment resolves names
    itself and is not covered."""
    pool = getattr(client._transport, "_pool", None)
    if pool is not None and not isinstance(pool._network_backend, _PublicOnlyBackend):
        pool._network_backend = _PublicOnlyBackend(pool._network_backend)


async def get_with_safe_redirects(
    client: httpx.AsyncClient, url: str, *, stream: bool = False, **kwargs
) -> httpx.Response:
    """GET that validates the URL and every redirect hop BEFORE requesting it
    (httpx's follow_redirects would already have hit an internal host by the
    time the final URL could be checked). Raises HTTPException if a hop is
    blocked or there are more than 5 redirects. Used for any fetch of a URL a
    user or a third-party listing controls. The address is checked again when the
    connection is made. With stream=True the body is unread and the caller closes it."""
    # validate_fetch_url does a blocking DNS lookup: keep it off the event loop
    # (the crawler calls this for many URLs).
    url_now = await asyncio.to_thread(validate_fetch_url, url)
    _guard(client)
    for _ in range(6):  # first request + up to 5 redirects
        if stream:
            request = client.build_request("GET", url_now, **kwargs)
            resp = await client.send(request, stream=True, follow_redirects=False)
        else:
            resp = await client.get(url_now, follow_redirects=False, **kwargs)
        if not resp.is_redirect:
            return resp
        await resp.aclose()
        url_now = await asyncio.to_thread(
            validate_fetch_url, str(resp.next_request.url)
        )
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail="Too many redirects. Paste the job description manually.",
    )


async def get_page(
    client: httpx.AsyncClient, url: str, max_bytes: int, **kwargs
) -> tuple[int, str]:
    """(status, page text) through the safe redirects, reading at most max_bytes."""
    resp = await get_with_safe_redirects(client, url, stream=True, **kwargs)
    try:
        content = bytearray()
        if resp.status_code == 200:
            async for chunk in resp.aiter_bytes():
                content += chunk
                if len(content) >= max_bytes:
                    break  # closing drops the rest unread
    finally:
        await resp.aclose()
    data = bytes(content[:max_bytes])
    try:
        return resp.status_code, data.decode(
            resp.charset_encoding or "utf-8", errors="replace"
        )
    except LookupError:
        return resp.status_code, data.decode("utf-8", errors="replace")


def page_text(html: str, limit: int = _MAX_TEXT) -> tuple[str, str]:
    """(title, readable text) of a fetched page."""
    parser = _TextExtractor()
    parser.feed(html)
    title = parser.title
    if not title:
        match = re.search(r"<title[^<>]{0,200}>([^<]{1,500})</title>", html, re.I)
        title = match.group(1).strip() if match else ""
    return title, parser.text[:limit]


async def fetch_job_page_text(url: str) -> dict:
    async with httpx.AsyncClient(timeout=_TIMEOUT, follow_redirects=False) as client:
        try:
            resp = await get_with_safe_redirects(
                client,
                url,
                stream=True,
                headers={
                    "User-Agent": f"{settings.app_name.replace(' ', '')}/1.0 (+manual-jd-fetch)"
                },
            )
            try:
                resp.raise_for_status()
                content = bytearray()
                async for chunk in resp.aiter_bytes():
                    content += chunk
                    if len(content) >= _MAX_BYTES:
                        break  # closing drops the rest unread
            finally:
                await resp.aclose()
        except httpx.HTTPStatusError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"URL returned HTTP {exc.response.status_code}.",
            ) from exc
        except httpx.RequestError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Could not fetch URL. Paste the job description manually.",
            ) from exc

        content = bytes(content[:_MAX_BYTES])
        charset = resp.charset_encoding or "utf-8"
        try:
            html = content.decode(charset, errors="replace")
        except LookupError:
            html = content.decode("utf-8", errors="replace")

    # one extra character tells whether anything had to be cut
    title, text = page_text(html, _MAX_TEXT + 1)
    if len(text) < 80:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Page had too little text. Paste the job description manually.",
        )

    return {
        "title": title,
        "text": text[:_MAX_TEXT],
        "truncated": len(text) > _MAX_TEXT,
    }
