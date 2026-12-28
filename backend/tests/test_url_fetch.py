"""Fetching a user's or a listing's URL: no private address, also not through a redirect
or a DNS answer that changes, and no more of the page than is used. No network beyond a
local server started by the test."""

import ipaddress
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpcore
import httpx
import pytest
from fastapi import HTTPException

from services import url_fetch

SECRET = "ZZOTHERUSERZZ"


# ── URL fetch: localhost and private addresses ──────────────────────────────


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost/",
        "http://127.0.0.1/",
        "http://127.1/",
        "http://2130706433/",
        "http://0x7f000001/",
        "http://0.0.0.0/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://10.0.0.1/",
        "http://172.16.0.1/",
        "http://192.168.1.1/",
        "http://169.254.169.254/latest/meta-data",
        "http://[fd00::1]/",
        "http://[fe80::1]/",
        "http://100.64.0.1/",
        "http://100.100.100.200/",
        "http://[64:ff9b::7f00:1]/",
        "http://user@127.0.0.1/",
        "http://foo.localhost/",
        "file:///etc/passwd",
        "gopher://127.0.0.1/",
    ],
)
def test_private_address_refused(url):
    with pytest.raises(HTTPException):
        url_fetch.validate_fetch_url(url)


HITS: list = []


class _Secret(BaseHTTPRequestHandler):
    def do_GET(self):
        HITS.append(self.path)
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"<title>internal</title>" + (SECRET + " ").encode() * 30)

    def log_message(self, *a):
        pass


@pytest.fixture
def internal_server():
    server = HTTPServer(("127.0.0.1", 0), _Secret)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_port
    server.shutdown()


@pytest.mark.anyio
async def test_dns_rebinding_cannot_reach_localhost(monkeypatch, internal_server):
    """The name answers with a public address when checked, 127.0.0.1 when connected."""
    real, seen = socket.getaddrinfo, []

    def rebind(host, port, *a, **k):
        if host in ("rebind.test", b"rebind.test"):
            seen.append(1)
            ip = "93.184.216.34" if len(seen) == 1 else "127.0.0.1"
            return real(ip, port, *a, **k)
        return real(host, port, *a, **k)

    monkeypatch.setattr(socket, "getaddrinfo", rebind)
    HITS.clear()
    url = f"http://rebind.test:{internal_server}/"
    try:
        await url_fetch.fetch_job_page_text(url)
    except HTTPException:
        pass
    assert len(seen) > 1, "inconclusive: the connect never looked the name up again"
    assert not HITS, "a request reached the localhost server"


@pytest.mark.anyio
async def test_dns_rebinding_cannot_read_a_page_through_the_shared_get(
    monkeypatch, internal_server
):
    """get_with_safe_redirects is what the crawler and listing check use."""
    real, seen = socket.getaddrinfo, []

    def rebind(host, port, *a, **k):
        if host in ("rebind.test", b"rebind.test"):
            seen.append(1)
            return real(
                "93.184.216.34" if len(seen) == 1 else "127.0.0.1", port, *a, **k
            )
        return real(host, port, *a, **k)

    monkeypatch.setattr(socket, "getaddrinfo", rebind)
    HITS.clear()
    body = ""
    async with httpx.AsyncClient(timeout=5) as c:
        try:
            r = await url_fetch.get_with_safe_redirects(
                c, f"http://rebind.test:{internal_server}/"
            )
            body = r.text
        except HTTPException:  # refused at connect
            pass
    assert SECRET not in body
    assert not HITS, "a request reached the localhost server"


@pytest.mark.anyio
async def test_redirect_to_localhost_refused(monkeypatch):
    monkeypatch.setattr(
        url_fetch,
        "_resolve_host_ips",
        lambda h: [
            ipaddress.ip_address("127.0.0.1" if h == "127.0.0.1" else "93.184.216.34")
        ],
    )
    hit = []

    def handler(request):
        hit.append(request.url.host)
        return httpx.Response(302, headers={"location": "http://127.0.0.1/admin"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        with pytest.raises(HTTPException):
            await url_fetch.get_with_safe_redirects(c, "http://public.test/")
    assert hit == ["public.test"]


@pytest.mark.anyio
async def test_fetched_body_is_not_downloaded_past_the_cap(monkeypatch):
    monkeypatch.setattr(
        url_fetch,
        "_resolve_host_ips",
        lambda h: [ipaddress.ip_address("93.184.216.34")],
    )
    pulled = []

    async def endless():
        for _ in range(200):  # 20 MB, cap is 512 KB
            pulled.append(100_000)
            yield b"<p>" + b"a " * 50_000

    real = httpx.AsyncClient
    monkeypatch.setattr(
        url_fetch.httpx,
        "AsyncClient",
        lambda **k: real(
            transport=httpx.MockTransport(
                lambda r: httpx.Response(200, content=endless())
            ),
            **k,
        ),
    )
    await url_fetch.fetch_job_page_text("http://public.test/")
    assert sum(pulled) < 2_000_000


def answers(monkeypatch, table: dict[str, list[str]]):
    """Each name returns its listed addresses in turn, then repeats the last one."""
    seen: dict[str, int] = {}

    def resolve(host):
        n = seen[host] = seen.get(host, 0) + 1
        ips = table.get(host, [host])
        return [ipaddress.ip_address(ips[min(n, len(ips)) - 1])]

    monkeypatch.setattr(url_fetch, "_resolve_host_ips", resolve)


class _Wire(httpcore.AsyncNetworkBackend):
    """Stands where the socket would be: records what is dialled, serves canned replies."""

    def __init__(self, *replies: bytes):
        self.dialled: list[str] = []
        self.replies = list(replies)

    async def connect_tcp(self, host, port, timeout=None, **kw):
        self.dialled.append(host)
        return httpcore.AsyncMockStream([self.replies.pop(0)])


def client_on(wire) -> httpx.AsyncClient:
    transport = httpx.AsyncHTTPTransport()
    transport._pool._network_backend = wire
    return httpx.AsyncClient(transport=transport)


def reply(status: str, body: str = "", extra_header: str = "") -> bytes:
    head = f"HTTP/1.1 {status}\r\nContent-Length: {len(body)}\r\n{extra_header}\r\n"
    return (head + body).encode()


@pytest.mark.anyio
async def test_the_checked_address_is_the_one_dialled(monkeypatch):
    answers(monkeypatch, {"jobs.test": ["93.184.216.34"]})
    wire = _Wire(reply("200 OK", "hello"))
    async with client_on(wire) as c:
        r = await url_fetch.get_with_safe_redirects(c, "http://jobs.test/1")
    assert r.text == "hello" and wire.dialled == ["93.184.216.34"]


@pytest.mark.anyio
@pytest.mark.parametrize("stream", [False, True])
async def test_redirect_target_is_checked_again_at_connect(monkeypatch, stream):
    answers(
        monkeypatch,
        {"jobs.test": ["93.184.216.34"], "evil.test": ["93.184.216.35", "127.0.0.1"]},
    )
    wire = _Wire(reply("302 Found", extra_header="Location: http://evil.test/\r\n"))
    async with client_on(wire) as c:
        with pytest.raises(HTTPException):
            await url_fetch.get_with_safe_redirects(
                c, "http://jobs.test/1", stream=stream
            )
    assert wire.dialled == ["93.184.216.34"]


@pytest.mark.parametrize(
    "ip", ["100.64.0.1", "100.127.255.254", "::ffff:100.100.100.200"]
)
def test_carrier_nat_range_refused(ip):
    assert url_fetch._ip_blocked(ipaddress.ip_address(ip))


@pytest.mark.parametrize("ip", ["100.63.255.255", "100.128.0.1", "93.184.216.34"])
def test_public_neighbours_allowed(ip):
    assert not url_fetch._ip_blocked(ipaddress.ip_address(ip))
