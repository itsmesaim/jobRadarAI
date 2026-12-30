"""The admin API through the real app: who may call it, and what the user then sees.

The route list is read from main.app, so a new admin route is covered without editing this file.
"""

import itertools
import importlib
import sys

import dotenv
import httpx
import pytest
from bson import ObjectId
from fastapi.routing import APIRoute

from config import settings
from core.security import create_access_token
from services import tracing

SECRET = "adm-test-path"
PREFIX = f"/{SECRET}"
FAKE_ID = "a" * 24


@pytest.fixture
def app(monkeypatch):
    """The real app, imported without loading .env into the environment or starting it."""
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: False)
    monkeypatch.setattr(tracing, "apply_env", lambda s: None)
    monkeypatch.setattr(settings, "admin_secret_path", SECRET)
    monkeypatch.setattr(settings, "admin_email", "boss@example.com")
    monkeypatch.setattr(settings, "jwt_secret", "t" * 64)
    # If a guard is ever missing, the handler must still not reach a paid API or send mail.
    for name in type(settings).model_fields:
        if name.endswith("_api_key") or name == "smtp_host":
            monkeypatch.setattr(settings, name, "")
    sys.modules.pop("main", None)
    yield importlib.import_module("main").app
    sys.modules.pop("main", None)


@pytest.fixture
async def env(app, mongo_db):
    uid, aid = ObjectId(), ObjectId()
    await mongo_db.users.insert_many(
        [
            {"_id": uid, "email": "u@example.com", "name": "U"},
            {"_id": aid, "email": "boss@example.com", "mfa": {"enabled": True}},
        ]
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://t",
    ) as c:
        yield (
            c,
            mongo_db,
            str(uid),
            {"Authorization": f"Bearer {create_access_token(str(uid))}"},
            {"Authorization": f"Bearer {create_access_token(str(aid))}"},
        )


_YEARS = itertools.count()


def _sample(schema: dict, defs: dict):
    """The smallest value that satisfies a JSON schema, so validation never hides the guard."""
    if "$ref" in schema:
        return _sample(defs[schema["$ref"].rsplit("/", 1)[-1]], defs)
    if "enum" in schema:
        return schema["enum"][0]
    if "const" in schema:
        return schema["const"]
    for key in ("anyOf", "oneOf"):
        if key in schema:
            options = [s for s in schema[key] if s.get("type") != "null"]
            return _sample(options[0], defs)
    kind = schema.get("type")
    if kind == "object" or "properties" in schema:
        props = schema.get("properties", {})
        return {k: _sample(props[k], defs) for k in schema.get("required", [])}
    if schema.get("format") == "date-time":
        # each one later than the last: an end must come after its start
        return f"{2030 + next(_YEARS)}-01-01T00:00:00Z"
    if kind == "string":
        return "x" * max(1, schema.get("minLength", 1))
    if kind in ("integer", "number"):
        return max(1, schema.get("minimum", schema.get("exclusiveMinimum", 0) + 1))
    return {"boolean": False, "array": []}.get(kind)


def _admin_requests(app) -> list[tuple[str, str, dict]]:
    """(method, url, httpx kwargs) for every admin route of the app."""
    spec = app.openapi()
    defs = spec.get("components", {}).get("schemas", {})
    out = []
    for path, operations in spec["paths"].items():
        if not path.startswith(PREFIX + "/"):
            continue
        for method, op in operations.items():
            url, kwargs, query = path, {}, {}
            for p in op.get("parameters", []):
                if p["in"] == "path":
                    s = p["schema"]
                    value = _sample(s, defs) if "enum" in s else FAKE_ID
                    url = url.replace("{%s}" % p["name"], str(value))
                elif p["in"] == "query" and p.get("required"):
                    query[p["name"]] = _sample(p["schema"], defs)
            if query:
                kwargs["params"] = query
            body = op.get("requestBody", {}).get("content", {})
            if "application/json" in body:
                kwargs["json"] = _sample(body["application/json"]["schema"], defs)
            out.append((method.upper(), url, kwargs))
    return out


def _from_admin_module(app) -> set[tuple[str, str]]:
    return {
        (m, r.path)
        for r in app.routes
        if isinstance(r, APIRoute) and r.endpoint.__module__ == "routes.admin"
        for m in r.methods
    }


@pytest.mark.anyio
async def test_every_admin_route_is_403_for_a_user_and_401_logged_out(app, env):
    from routes import admin

    c, _, _, user, _ = env
    requests = _admin_requests(app)
    # Nothing may slip past the list: every route in routes/admin.py is under the prefix.
    assert len(requests) >= len(admin.router.routes) > 40

    wrong = []
    for method, url, kwargs in requests:
        for who, headers, want in (("user", user, 403), ("logged out", {}, 401)):
            r = await c.request(method, url, headers=headers, **kwargs)
            if r.status_code != want:
                wrong.append(f"{who}: {method} {url} -> {r.status_code}, want {want}")
    assert not wrong, "\n".join(wrong)


@pytest.mark.anyio
async def test_credits_the_admin_adds_show_in_the_users_own_api(env, monkeypatch):
    monkeypatch.setattr(settings, "credit_tokens", 1000)
    c, _, uid, user, admin = env

    async def mine():
        r = await c.get("/crawler/status", headers=user)
        assert r.status_code == 200, r.text
        return r.json()["topup_credits_remaining"]

    assert await mine() == 0
    r = await c.post(
        f"{PREFIX}/users/{uid}/credits", headers=admin, json={"credits": 500}
    )
    assert r.status_code == 200, r.text
    assert await mine() == 500


@pytest.mark.anyio
async def test_free_tier_reset_removes_private_limits(env, monkeypatch):
    monkeypatch.setattr(settings, "credit_tokens", 1000)
    c, db, uid, _, admin = env
    url = f"{PREFIX}/users/{uid}/access"
    free = (await c.get(f"{PREFIX}/users/{uid}", headers=admin)).json()
    private = {
        "search_limit": 9,
        "rating_limit": 9,
        "daily_token_limit": 7000,
        "monthly_token_limit": 90_000,
    }
    assert (await c.patch(url, headers=admin, json=private)).status_code == 200
    await db.users.update_one(
        {"_id": ObjectId(uid)}, {"$set": {"admin_overrides.apply_pack_limit": 9}}
    )

    r = await c.patch(
        url, headers=admin, json={"full_access": False, "reset_limits": True}
    )
    assert r.status_code == 200, r.text

    overrides = (await db.users.find_one({"_id": ObjectId(uid)}))["admin_overrides"]
    assert overrides == {"full_access": False, "full_access_until": None}
    for key in ("search_limit", "daily_token_limit", "monthly_token_limit"):
        assert r.json()[key] == free[key], key
    assert r.json()["monthly_token_limit"] > 0
