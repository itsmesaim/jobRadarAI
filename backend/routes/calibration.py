"""Settings, "Rating calibration": the user sees and deletes their own rating feedback and
the rules drawn from it. Every query is keyed by the signed-in user's id. Deleting costs no
credits and calls no model; only the rebuild that follows does, in the background."""

from bson import ObjectId
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field

from database import get_database
from deps import get_current_user
from services.calibration import (
    MAX_DELETED_RULES,
    MIN_FEEDBACK_FOR_CALIBRATION,
    active_rules,
    clear_rules,
    regenerate_calibration_notes,
    same_rule,
    split_rules,
)
from services.rating import feedback_stance

router = APIRouter(prefix="/users/calibration", tags=["calibration"])


class DeleteRules(BaseModel):
    rule: str | None = Field(default=None, max_length=2000)
    all: bool = False


async def _rebuild(user_id: str) -> None:
    try:
        await regenerate_calibration_notes(user_id)
    except Exception as e:  # the rules stay cleared until the next rebuild
        print(f"[calibration] rebuild failed: {e}")


@router.get("")
async def get_calibration(user=Depends(get_current_user)):
    db = get_database()
    user_id = str(user["_id"])
    key = f"rating_feedback.{user_id}"
    jobs = (
        await db.jobs.find({key: {"$exists": True}}, {"title": 1, "company": 1, key: 1})
        .sort(f"{key}.created_at", -1)
        .to_list(length=500)
    )
    feedback = []
    for job in jobs:
        entry = job["rating_feedback"][user_id]
        feedback.append(
            {
                "job_id": str(job["_id"]),
                "title": job.get("title") or "Untitled",
                "company": job.get("company") or "",
                "direction": feedback_stance(entry),
                "comment": entry.get("comment") or "",
                "stars": entry.get("stars"),
                "created_at": entry.get("created_at"),
            }
        )
    rules = await active_rules(db, user_id)
    fresh = await db.users.find_one(
        {"_id": ObjectId(user_id)}, {"calibration_notes_updated_at": 1}
    )
    return {
        "feedback": feedback,
        "rules": rules,
        "min_feedback": MIN_FEEDBACK_FOR_CALIBRATION,
        "updated_at": (fresh or {}).get("calibration_notes_updated_at"),
    }


@router.delete("/feedback/{job_id}")
async def delete_feedback(
    job_id: str, background_tasks: BackgroundTasks, user=Depends(get_current_user)
):
    db = get_database()
    user_id = str(user["_id"])
    key = f"rating_feedback.{user_id}"
    mine = {key: {"$exists": True}}
    if ObjectId.is_valid(job_id):
        mine["_id"] = ObjectId(job_id)
    if "_id" not in mine or not await db.jobs.find_one(mine, {"_id": 1}):
        raise HTTPException(status_code=404, detail="Feedback not found.")
    # The rules may rest on this entry, so they go too. Cleared before (a crash after the
    # delete leaves no rules behind) and after (a rebuild that started in between is stale).
    await clear_rules(db, user_id)
    await db.jobs.update_one(mine, {"$unset": {key: ""}})
    await clear_rules(db, user_id)
    background_tasks.add_task(_rebuild, user_id)
    return {"message": "Feedback deleted."}


@router.post("/rules/delete")
async def delete_rules(body: DeleteRules, user=Depends(get_current_user)):
    db = get_database()
    user_id = str(user["_id"])
    doc = await db.users.find_one({"_id": ObjectId(user_id)}) or {}
    current = split_rules(doc.get("calibration_notes") or "")
    if body.all:
        gone = current
    elif body.rule and body.rule in current:
        gone = [body.rule]
    else:
        raise HTTPException(
            status_code=404, detail="That rule is not there any more. Reload the page."
        )
    if gone:
        kept = [r for r in current if not any(same_rule(r, g) for g in gone)]
        await db.users.update_one(
            {"_id": ObjectId(user_id)},
            {
                "$push": {
                    "calibration_deleted_rules": {
                        "$each": gone,
                        "$slice": -MAX_DELETED_RULES,
                    }
                },
                "$set": {"calibration_notes": "\n".join(kept)},
                "$inc": {"calibration_rev": 1},
            },
        )
    return {"rules": await active_rules(db, user_id)}
