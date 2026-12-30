"""Plans the admin defines: credits a day and a month, and searches a day. Everybody without a
plan is on the free tier (services/ai_credits.get_free_tier). No plan can be unlimited."""

from datetime import datetime, timezone

from bson import ObjectId

from config import settings
from database import get_database


def live_plan_id(user: dict) -> str | None:
    """The plan the user is on now. None is the free tier, also once the end date has passed."""
    plan = (user or {}).get("plan") or {}
    until = plan.get("until")
    if until:
        until = until if until.tzinfo else until.replace(tzinfo=timezone.utc)
        if until <= datetime.now(timezone.utc):
            return None
    return plan.get("id")


async def plan_of(user: dict) -> dict | None:
    pid = live_plan_id(user)
    if not pid:
        return None
    return await get_database().plans.find_one({"_id": ObjectId(pid)})


def search_limit(user: dict, plan: dict | None) -> int:
    own = (user.get("admin_overrides") or {}).get("search_limit")
    if own is not None:
        return own
    return plan["searches"] if plan else settings.free_search_limit
