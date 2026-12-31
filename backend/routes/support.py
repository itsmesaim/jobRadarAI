"""Users send reports and requests here instead of emailing the admin."""

from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field, field_validator

import jwt
from bson import ObjectId

from config import settings
from database import get_database
from deps import get_current_user

router = APIRouter(prefix="/support", tags=["support"])

DAILY_LIMIT = 5
Kind = Literal["more_credits", "bug", "question", "other"]


class SupportMessage(BaseModel):
    kind: Kind
    message: str = Field(max_length=2000)

    @field_validator("message")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Write a message first.")
        return v


@router.post("/messages")
async def send_message(body: SupportMessage, user=Depends(get_current_user)):
    db = get_database()
    since = datetime.now(timezone.utc) - timedelta(hours=24)
    sent = await db.support_messages.count_documents(
        {"user_id": str(user["_id"]), "created_at": {"$gte": since}}
    )
    if sent >= DAILY_LIMIT:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="You have sent several messages today. We will get back to you.",
        )
    await db.support_messages.insert_one(
        {
            "user_id": str(user["_id"]),
            "email": user.get("email", ""),
            "name": user.get("name", ""),
            "kind": body.kind,
            "message": body.message,
            "status": "open",
            "created_at": datetime.now(timezone.utc),
        }
    )
    return {"message": "Sent. We will reply by email."}


class MarketingBody(BaseModel):
    opt_in: bool


@router.get("/marketing")
async def get_marketing(user=Depends(get_current_user)):
    return {"opt_in": bool(user.get("marketing_opt_in"))}


@router.put("/marketing")
async def set_marketing(body: MarketingBody, user=Depends(get_current_user)):
    await get_database().users.update_one(
        {"_id": user["_id"]}, {"$set": {"marketing_opt_in": body.opt_in}}
    )
    return {"opt_in": body.opt_in}


# purpose in the link: what it switches off, and what the page says
_UNSUBSCRIBE = {
    "unsubscribe": ("marketing_opt_in", "offers or feature news"),
    "unsubscribe_reminders": ("email_reminders_enabled", "job reminder emails"),
}


def unsubscribe_token(user_id: str, purpose: str = "unsubscribe") -> str:
    return jwt.encode(
        {"sub": user_id, "purpose": purpose},
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )


@router.get("/unsubscribe", response_class=HTMLResponse)
async def unsubscribe(token: str):
    try:
        data = jwt.decode(
            token, settings.jwt_secret, algorithms=[settings.jwt_algorithm]
        )
        if data.get("purpose") not in _UNSUBSCRIBE or not ObjectId.is_valid(
            data.get("sub", "")
        ):
            raise ValueError
    except Exception:
        raise HTTPException(status_code=400, detail="This link is not valid.")
    field, what = _UNSUBSCRIBE[data["purpose"]]
    await get_database().users.update_one(
        {"_id": ObjectId(data["sub"])}, {"$set": {field: False}}
    )
    return HTMLResponse(
        "<!doctype html><meta charset=utf-8><title>Unsubscribed</title>"
        "<body style='font-family:sans-serif;max-width:480px;margin:15vh auto;padding:0 16px'>"
        f"<h1>You are unsubscribed</h1><p>You will no longer get {what} from {settings.app_name}. "
        "Important account and service notices still reach you.</p></body>"
    )
