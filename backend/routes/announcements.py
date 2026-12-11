"""In-app announcements (downtime, new features, sales) shown to users."""

from datetime import datetime, timezone

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException

from database import get_database
from deps import get_current_user

router = APIRouter(prefix="/announcements", tags=["announcements"])


def public_view(d: dict) -> dict:
    return {
        "id": str(d["_id"]),
        "title": d["title"],
        "body": d["body"],
        "kind": d["kind"],
        "link_url": d.get("link_url"),
        "link_label": d.get("link_label"),
    }


@router.get("/active")
async def active_announcements(user=Depends(get_current_user)):
    now = datetime.now(timezone.utc)
    dismissed = [
        ObjectId(x)
        for x in user.get("dismissed_announcements", [])
        if ObjectId.is_valid(x)
    ]
    query = {
        "active": True,
        "_id": {"$nin": dismissed},
        "$and": [
            {"$or": [{"starts_at": None}, {"starts_at": {"$lte": now}}]},
            {"$or": [{"ends_at": None}, {"ends_at": {"$gt": now}}]},
        ],
    }
    docs = (
        await get_database().announcements.find(query).sort("created_at", -1).to_list(5)
    )
    return {"announcements": [public_view(d) for d in docs]}


@router.post("/{announcement_id}/dismiss")
async def dismiss(announcement_id: str, user=Depends(get_current_user)):
    if not ObjectId.is_valid(announcement_id):
        raise HTTPException(status_code=404, detail="Not found.")
    await get_database().users.update_one(
        {"_id": user["_id"]},
        {"$addToSet": {"dismissed_announcements": announcement_id}},
    )
    return {"message": "Dismissed."}
