"""Offers the admin runs: extra credits, or a free tailored CV, for a limited time.

An offer is one document in `promos`. A user who gets it holds their own part on the user
document (`promo_credits.<offer id>` or `promo_packs.<offer id>`), so what is given can never
be more than `amount` x `max_people`. Offer credits are spent before the daily allowance and
end with the offer."""

import logging
from contextvars import ContextVar
from datetime import datetime, timezone

from bson import ObjectId
from pymongo import ReturnDocument

from config import settings
from database import get_database

log = logging.getLogger(__name__)
_FREE_HOLD = "offer:"
_NO_CHARGE: ContextVar[bool] = ContextVar("offer_no_charge", default=False)


class PromoError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _live(part: dict) -> bool:
    end = part["expires_at"]
    return (end if end.tzinfo else end.replace(tzinfo=timezone.utc)) > _now()


def _buckets(user: dict) -> list[tuple[str, dict]]:
    """The user's live offer credits, the one that ends first comes first."""
    parts = ((user or {}).get("promo_credits") or {}).items()
    return sorted(
        ((k, p) for k, p in parts if _live(p)), key=lambda kp: kp[1]["expires_at"]
    )


def credits_left(user: dict) -> int:
    """Quota units left from offers."""
    return sum(max(0, p["tokens"] - p["used"]) for _, p in _buckets(user))


def ends_at(user: dict) -> datetime | None:
    return next(
        (p["expires_at"] for _, p in _buckets(user) if p["tokens"] > p["used"]), None
    )


def packs_left(user: dict) -> int:
    parts = ((user or {}).get("promo_packs") or {}).values()
    return sum(p["left"] for p in parts if _live(p))


def split_charge(user: dict, units: int) -> dict[str, int]:
    """Which offers pay for `units`, as {offer id: units}. The rest is the allowance's."""
    out: dict[str, int] = {}
    for key, part in _buckets(user):
        take = min(units, max(0, part["tokens"] - part["used"]))
        if take > 0:
            out[key] = take
            units -= take
    return out


# ── getting an offer ─────────────────────────────────────────────────────────
def _allowed(promo: dict, user: dict) -> bool:
    from services.plans import live_plan_id

    audience = promo.get("audience", "all")
    return audience == "all" or audience == (live_plan_id(user) or "free")


async def _grant(user_id, promo: dict) -> bool:
    """Give one user their part. False when they had it, or every place is taken."""
    db, pid = get_database(), str(promo["_id"])
    if promo["kind"] == "pack":
        path, part = "promo_packs", {"left": promo["amount"]}
    else:
        units = promo["amount"] * max(1, settings.credit_tokens)
        path, part = "promo_credits", {"tokens": units, "used": 0}
    field, me = f"{path}.{pid}", {"_id": ObjectId(str(user_id))}
    empty = {k: 0 for k in part} | {"expires_at": promo["ends_at"]}
    # An empty part first: of one user's parallel requests only one goes on to take a place,
    # so nobody else is told that the offer is full while it is not.
    mine = await db.users.update_one(
        {**me, field: {"$exists": False}}, {"$set": {field: empty}}
    )
    if not mine.modified_count:
        return False
    # Then the place, counted by the database: never more people than allowed.
    seat = await db.promos.find_one_and_update(
        {
            "_id": promo["_id"],
            "stopped": False,
            "$expr": {"$lt": ["$claimed", "$max_people"]},
        },
        {"$inc": {"claimed": 1}},
    )
    if not seat:
        await db.users.update_one(me, {"$unset": {field: ""}})
        return False
    await db.users.update_one(
        me, {"$set": {f"{field}.{k}": v for k, v in part.items()}}
    )
    return True


async def claim_live(user: dict) -> dict:
    """Give the user every running offer that needs no code. Returns the user as it is now.
    A failure here must never stop the AI call it runs before."""
    try:
        now, got = _now(), False
        have = {**(user.get("promo_credits") or {}), **(user.get("promo_packs") or {})}
        cursor = get_database().promos.find(
            {
                "code": None,
                "stopped": False,
                "starts_at": {"$lte": now},
                "ends_at": {"$gt": now},
                "$expr": {"$lt": ["$claimed", "$max_people"]},
            }
        )
        async for promo in cursor:
            if str(promo["_id"]) not in have and _allowed(promo, user):
                got = await _grant(user["_id"], promo) or got
        if got:
            return await get_database().users.find_one(
                {"_id": ObjectId(str(user["_id"]))}
            )
    except Exception:
        log.warning("offers could not be read", exc_info=True)
    return user


async def redeem(user: dict, code: str) -> dict:
    now = _now()
    promo = await get_database().promos.find_one({"code": code.strip().upper()})
    if not promo or promo["stopped"]:
        raise PromoError(404, "This code is not valid.")
    if promo["starts_at"].replace(tzinfo=timezone.utc) > now:
        raise PromoError(409, "This code does not work yet.")
    if promo["ends_at"].replace(tzinfo=timezone.utc) <= now:
        raise PromoError(409, "This code has ended.")
    if not _allowed(promo, user):
        raise PromoError(403, "This code is not for your plan.")
    pid = str(promo["_id"])
    if any(pid in (user.get(k) or {}) for k in ("promo_credits", "promo_packs")):
        raise PromoError(409, "You have already used this code.")
    if not await _grant(user["_id"], promo):
        raise PromoError(409, "Every place for this code is taken.")
    return promo


# ── a free tailored CV ───────────────────────────────────────────────────────
def is_free_pack(hold_id: str) -> bool:
    return hold_id.startswith(_FREE_HOLD)


def charge_nothing() -> None:
    """Every model call made by this task from now on costs the user nothing."""
    _NO_CHARGE.set(True)


def no_charge() -> bool:
    return _NO_CHARGE.get()


async def take_pack(user: dict) -> str:
    """Use one free CV. Returns a hold id, or "" when the user has none."""
    for key, part in ((user or {}).get("promo_packs") or {}).items():
        if part["left"] <= 0 or not _live(part):
            continue
        taken = await get_database().users.find_one_and_update(
            {"_id": ObjectId(str(user["_id"])), f"promo_packs.{key}.left": {"$gt": 0}},
            {"$inc": {f"promo_packs.{key}.left": -1}},
            return_document=ReturnDocument.AFTER,
        )
        if taken:
            return _FREE_HOLD + key
    return ""


async def return_pack(user_id: str, hold_id: str) -> None:
    if is_free_pack(hold_id):
        key = hold_id.removeprefix(_FREE_HOLD)
        await get_database().users.update_one(
            {"_id": ObjectId(user_id), f"promo_packs.{key}": {"$exists": True}},
            {"$inc": {f"promo_packs.{key}.left": 1}},
        )


async def stop(promo_id: ObjectId) -> dict | None:
    """End an offer now. What users did not spend yet ends too."""
    db, now = get_database(), _now()
    promo = await db.promos.find_one_and_update(
        {"_id": promo_id}, {"$set": {"stopped": True, "stopped_at": now}}
    )
    if promo:
        path = "promo_packs" if promo["kind"] == "pack" else "promo_credits"
        field = f"{path}.{promo_id}"
        await db.users.update_many(
            {field: {"$exists": True}}, {"$set": {f"{field}.expires_at": now}}
        )
        if promo.get("announcement_id"):
            await db.announcements.update_one(
                {"_id": promo["announcement_id"]}, {"$set": {"active": False}}
            )
    return promo
