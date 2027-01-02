"""
Server-side URL fetch for manual JD paste - replaces client-side allorigins.win.

Blocks SSRF targets (private IPs, localhost, metadata hosts).
"""

import asyncio
import html as html_lib
import ipaddress
import json
import re
from datetime import datetime, timezone

from config import settings
import socket
from html.parser import HTMLParser
from urllib.parse import urlparse

import httpcore
import httpx

from fastapi import HTTPException, status

from services.countries import country_from_source
from services.jd_text import (
    JD_PROMPT_CHARS,
    MIN_JD_LENGTH,
    is_cut_off,
    is_incomplete_jd,
)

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


_SKIPPED = ("script", "style", "nav", "footer", "header")
# Tags that start a new line on the page.
_LINES = frozenset(
    "address article aside blockquote br dd div dl dt fieldset figure footer form h1 h2 h3 "
    "h4 h5 h6 header hr li main nav noscript ol p pre section table template tr ul".split()
)


class _TextExtractor(HTMLParser):
    """The readable text of a page, one line per paragraph or list item, without its menus.
    Also collects the page's own data (ld+json)."""

    def __init__(self):
        super().__init__()
        self._skip_depth = 0
        self._pre_depth = 0
        self._parts: list[str] = []
        self._title: list[str] = []
        self._in_title = False
        self._ld: list[str] | None = None
        self.ld_json: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in _LINES:
            self._parts.append("\n")
        if tag in _SKIPPED:
            self._skip_depth += 1
            if tag == "script" and dict(attrs).get("type") == "application/ld+json":
                self._ld = []
        elif tag == "title":
            self._in_title = True
        elif tag == "pre":
            self._pre_depth += 1

    def handle_endtag(self, tag):
        if tag == "script" and self._ld is not None:
            self.ld_json.append("".join(self._ld))
            self._ld = None
        if tag in _SKIPPED and self._skip_depth:
            self._skip_depth -= 1
        elif tag == "title":
            self._in_title = False
        elif tag == "pre" and self._pre_depth:
            self._pre_depth -= 1
        if tag in _LINES:
            self._parts.append("\n")

    def handle_data(self, data):
        if self._ld is not None:
            self._ld.append(data)
        elif self._skip_depth:
            return
        elif self._in_title:
            self._title.append(data)
        else:
            # a line break in the source is only a space, unless the text is laid out by hand
            data = data if self._pre_depth else re.sub(r"\s+", " ", data)
            self._parts.append(data)

    @property
    def text(self) -> str:
        lines = " ".join(self._parts).split("\n")
        return "\n".join(s for line in lines if (s := " ".join(line.split())))

    @property
    def title(self) -> str:
        return "".join(self._title).strip()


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


def _read(html: str) -> _TextExtractor:
    parser = _TextExtractor()
    parser.feed(html)
    return parser


def _as_text(value) -> str:
    """Plain text of a value in the job data, which may be HTML, also escaped HTML."""
    if not isinstance(value, str):
        return ""
    if "<" not in value:
        value = html_lib.unescape(value)
    return _read(value).text if "<" in value else value.strip()


def _first(value) -> dict:
    value = value[0] if isinstance(value, list) and value else value
    return value if isinstance(value, dict) else {}


def _job_posting(blocks: list[str]) -> dict:
    """The page's own job data (schema.org JobPosting). {} when there is none, or several:
    then it is not known which one the link is about."""
    found = []
    for block in blocks:
        try:
            data = json.loads(block, strict=False)
        except (ValueError, RecursionError):
            continue
        items = list(data) if isinstance(data, list) else [data]
        for item in items[:]:
            if isinstance(item, dict) and isinstance(item.get("@graph"), list):
                items += item["@graph"]
        for item in items:
            kind = item.get("@type") if isinstance(item, dict) else None
            if "JobPosting" in (kind if isinstance(kind, list) else [kind]):
                found.append(item)
    if not found or any(item != found[0] for item in found):
        return {}
    job = found[0]
    company = job.get("hiringOrganization")
    company = company if isinstance(company, str) else _first(company).get("name")
    # Several places: the first one would be a guess, so only a single one is used.
    places = job.get("jobLocation")
    place = {} if isinstance(places, list) and len(places) > 1 else _first(places)
    address = place.get("address")
    if isinstance(address, str):
        where = [address]
    else:
        names = ("addressLocality", "addressRegion", "addressCountry")
        where = [_first(address).get(n) for n in names]
        where = [w.get("name") if isinstance(w, dict) else w for w in where]
        where[-1] = country_from_source(where[-1]) or where[-1]  # "IE" is Ireland
    where = [w for w in map(_as_text, where) if w]
    return {
        "title": _as_text(job.get("title")),
        "company": _as_text(company),
        "location": ", ".join(dict.fromkeys(where)),
        "text": _as_text(job.get("description")),
        "closes": _as_text(job.get("validThrough"))[:10],
    }


# A sentence of a sign-in form, and nothing else. Matched with single spaces between words.
_SIGN_IN = re.compile(
    r"(?:sign|log) ?(?:in|up|on)(?: \w+){0,11}"
    r"|(?:forgot|reset|new here|new to|join now)(?: \w+){0,8}"
    r"|by (?:continuing|signing|logging|clicking)\b.*"
    r"|(?:don t|already) have an account(?: \w+){0,5}"
    r"|create (?:an |your )?account|(?:remember|keep) me(?: \w+){0,3}|continue with \w+"
    r"|(?:or|e ?mail|password|username|address|phone|show)"
    r"(?: (?:or|e ?mail|password|username|address|phone|show))*",
    re.I,
)
# PDF, zip and .docx, old .doc
_FILE_STARTS = (b"%PDF-", b"PK\x03\x04", b"\xd0\xcf\x11\xe0")


def _only_a_sign_in(text: str) -> bool:
    """Every sentence is part of a sign-in form. One other sentence may be the job."""
    said = (re.sub(r"\W+", " ", s).strip() for s in re.split(r"[\n.!?]+", text))
    return all(_SIGN_IN.fullmatch(s) for s in said if s)


def _is_file(content: bytes, kind: str) -> bool:
    """A document or other binary file, whatever the site calls it. Text that is only
    labelled oddly is still read."""
    as_text = kind.startswith("text/") or kind.endswith(("html", "xml"))
    return content.startswith(_FILE_STARTS) or (b"\0" in content and not as_text)


def _title_of(page: _TextExtractor, html: str) -> str:
    if page.title:
        return page.title
    match = re.search(r"<title[^<>]{0,200}>([^<]{1,500})</title>", html, re.I)
    return match.group(1).strip() if match else ""


def page_text(html: str, limit: int = _MAX_TEXT) -> tuple[str, str]:
    """(title, readable text) of a fetched page."""
    page = _read(html)
    return _title_of(page, html), page.text[:limit]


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
        kind = resp.headers.get("content-type", "").split(";")[0].strip().lower()
        if _is_file(content, kind):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="That link is a file, not a web page. Paste the job description manually.",
            )
        charset = resp.charset_encoding or "utf-8"
        try:
            html = content.decode(charset, errors="replace")
        except LookupError:
            html = content.decode("utf-8", errors="replace")

    # Off the event loop: a page can be made to take long.
    return await asyncio.to_thread(_job_page, html, kind)


def _job_page(html: str, kind: str) -> dict:
    """What `fetch_job_page_text` answers for this page. Raises when it is not a job post.

    `text` is shown and saved. `guess_text` is what company, title and place are guessed
    from: one line, so a bullet is not a label, and without the `unread` blocks, which only
    the page's own data says."""
    if kind == "text/plain":
        html = f"<pre>{html}"  # its line breaks are its layout
    page = _read(html)
    job = _job_posting(page.ld_json)
    title, text = _title_of(page, html), page.text
    guess, unread = text, []
    posted = job.get("text", "")
    if is_incomplete_jd(posted) or is_cut_off(posted):  # a summary of the post
        if text and _only_a_sign_in(text):
            if not posted:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="That page asks you to sign in. Paste the job description manually.",
                )
            text, guess = f"{posted}\n{text}", posted
    elif " ".join(posted.split())[:200] not in " ".join(text.split()):
        # The page does not show the description. Either one may be the full post, so both
        # are kept. The page goes first, unless it has hardly any text: a cut takes the end.
        parts = (posted, text) if len(text) < MIN_JD_LENGTH else (text, posted)
        text = "\n".join(parts)
        if len(guess) < MIN_JD_LENGTH:
            guess = f"{posted}\n{guess}"
        else:
            unread.append(posted[: _MAX_TEXT - len(parts[0]) - 1].strip())
    closes = job.get("closes", "")
    today = datetime.now(timezone.utc).date().isoformat()
    # A past date on a page that is still up is more likely wrong than the page.
    if re.fullmatch(r"\d{4}-\d\d-\d\d", closes) and closes >= today:
        line = f"Closing date: {closes}"
        text = f"{line}\n{text}"  # first: only the start is searched
        unread.append(line)
    if len(text) < 80:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Page had too little text. Paste the job description manually.",
        )

    return {
        "title": job.get("title") or title.split("|")[0].strip()[:80],
        "company": job.get("company", ""),
        "location": job.get("location", ""),
        "page_title": title,
        "text": text[:_MAX_TEXT],
        "guess_text": " ".join(guess.split())[:_MAX_TEXT],
        "unread": unread,
        "truncated": len(text) > _MAX_TEXT,
    }
