"""AUDIT T7: every URL the frontend calls is a route the backend has, with that method."""

import re
from pathlib import Path

from routes import (
    admin,
    announcements,
    auth,
    calibration,
    crawler,
    cv,
    jobs,
    support,
    users,
)

API_TS = Path(__file__).resolve().parents[2] / "frontend" / "src" / "api" / "index.ts"
# api.get<T>("..."), downloadFile(`...`), fetch(buildUrl(`...`), { method: "POST" })
CALL = re.compile(
    r"(?:\bapi\.(get|post|put|patch|delete)(?:<[^()]*?>)?|downloadFile|buildUrl)"
    r"\(\s*([\"'`])(.*?)\2([^;]{0,80})",
    re.S,
)
ADMIN = "/ADMIN"


def _backend() -> list[tuple[str, list[str]]]:
    mine = (announcements, auth, calibration, crawler, cv, jobs, support, users)
    routes = [(m, r.path) for x in mine for r in x.router.routes for m in r.methods]
    routes += [(m, ADMIN + r.path) for r in admin.router.routes for m in r.methods]
    return [(method, path.split("/")) for method, path in routes]


def _source() -> str:
    text = API_TS.read_text(encoding="utf-8")
    return re.sub(r"(?m)^\s*//.*$", "", text)  # an example in a comment is not a call


def _frontend() -> list[tuple[str, str]]:
    calls = []
    for verb, _, url, after in CALL.findall(_source()):
        url = url.replace("${basePath}", ADMIN).split("?")[0]
        url = re.sub(r"\$\{[^}]*\}", "{}", re.sub(r"\$\{[^}]*$", "", url))
        posted = 'method: "POST"' in after
        calls.append((verb.upper() or ("POST" if posted else "GET"), url))
    return calls


def _same(front: str, back: str) -> bool:
    return back.startswith("{") or front == back


def test_every_frontend_call_has_a_backend_route():
    calls, routes = _frontend(), _backend()
    written = re.findall(r"\bapi\.(?:get|post|put|patch|delete)\b[<(]", _source())
    read = [verb for verb, *_ in CALL.findall(_source()) if verb]
    assert len(read) == len(written), "a call the pattern cannot read"
    missing = [
        f"{method} {url}"
        for method, url in calls
        if not any(
            method == m
            and len(url.split("/")) == len(parts)
            and all(map(_same, url.split("/"), parts))
            for m, parts in routes
        )
    ]
    assert not missing
