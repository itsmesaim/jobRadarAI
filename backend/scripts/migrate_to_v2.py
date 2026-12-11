"""Copy the live database into a fresh jobradar_v2.

DRY RUN BY DEFAULT: reads the source, prints counts, writes nothing.
Add --apply to write. Nothing is ever written to the source database.

    cd backend
    uv run python scripts/migrate_to_v2.py                # dry run
    uv run python scripts/migrate_to_v2.py --apply        # write to jobradar_v2
    uv run python scripts/migrate_to_v2.py --probe        # also test each model name live

Source defaults to MONGO_DB (jobradar), target to jobradar_v2; MONGO_URI is used for both.
Output is counts only: never an email, name, password hash or CV text.

What is copied
- users: every account, with usage counters and running-task locks removed, and token_version
  raised by one. Logins and password-reset links are signed tokens that carry token_version,
  so every old session and reset link stops working in v2. No tokens are stored to copy.
  credits_topup (bought credits) is NOT copied: old top-ups are counted in old token units and
  the new credits are priced in USD. The script only reports how many users still hold a top-up and
  the total old tokens left; you regrant by hand.
- jobs: per user, only jobs the user acted on: a pipeline status other than NEW (saved,
  applied, interviewing, offer, rejected ...), a chat thread (the only free text a user adds
  to a job) or a rejection reason. In-flight pack locks are dropped.
- rating_models: all rows, with is_default cleared. No default is set in v2.
  Model names are checked for shape; --probe also asks the provider (one tiny call each,
  no user data) and reports names it rejects.
- ai_prices and ai_price_history: copied as they are (model names and prices only).
- custom LaTeX templates: each is run through the same sanitiser as upload. A template that
  fails is reported and NOT copied (the user is copied without it and falls back to a
  built-in template).
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pymongo import MongoClient  # noqa: E402

from services.latex_template_safe import sanitize_and_validate_latex  # noqa: E402
from services.limits import topup_remaining  # noqa: E402

TEMPLATE_FIELDS = (
    "cv_latex_template",
    "cv_latex_template_name",
    "cv_latex_template_updated_at",
)
USER_FIELDS_DROPPED = ("usage", "tasks", "credits_topup")
KNOWN_PROVIDERS = {
    "ollama",
    "xai",
    "anthropic",
    "mistral",
    "openai",
    "deepseek",
    "claude",
}
_MODEL_SHAPE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/\-]{1,99}$")


def _acted_on(job: dict, uid: str) -> bool:
    status = job.get(f"status_{uid}")
    if status and status != "NEW":
        return True
    if (job.get("job_threads") or {}).get(uid):
        return True
    return bool(job.get(f"rejection_reason_{uid}"))


def _model_problem(row: dict) -> str | None:
    provider = str(row.get("provider") or "").strip().lower()
    model = str(row.get("model") or "").strip()
    if provider not in KNOWN_PROVIDERS:
        return "unknown provider"
    if not model:
        return "empty model name"
    if not _MODEL_SHAPE.match(model):
        return "model name has an odd shape"
    return None


def migrate(
    client, source: str, target: str, *, apply: bool = False, probe=None
) -> dict:
    """Returns counts only. `probe(provider, model) -> {"ok": bool}` is optional."""
    if source == target:
        raise ValueError("source and target database are the same")
    src, dst = client[source], client[target]
    out = {
        "mode": "apply" if apply else "dry-run",
        "users": 0,
        "users_usage_reset": 0,
        "users_token_version_raised": 0,
        "users_with_remaining_topup": 0,
        "old_topup_tokens_remaining": 0,
        "jobs_seen": 0,
        "jobs_copied": 0,
        "jobs_skipped_not_acted_on": 0,
        "models": 0,
        "models_default_cleared": 0,
        "models_invalid_shape": 0,
        "models_rejected_by_provider": 0,
        "prices": 0,
        "price_history": 0,
        "templates_checked": 0,
        "templates_failed": 0,
        "templates_copied": 0,
    }
    users_out, jobs_out = [], []
    failed_templates: set = set()

    for user in src.users.find({}):
        out["users"] += 1
        uid = str(user["_id"])
        doc = {k: v for k, v in user.items() if k not in USER_FIELDS_DROPPED}
        left = topup_remaining(user)
        if left > 0:
            out["users_with_remaining_topup"] += 1
            out["old_topup_tokens_remaining"] += left
        if "usage" in user or "tasks" in user:
            out["users_usage_reset"] += 1
        doc["token_version"] = int(user.get("token_version", 1) or 1) + 1
        out["users_token_version_raised"] += 1
        tpl = (user.get("cv_latex_template") or "").strip()
        if tpl:
            out["templates_checked"] += 1
            try:
                sanitize_and_validate_latex(tpl)
                out["templates_copied"] += 1
            except ValueError:
                out["templates_failed"] += 1
                for f in TEMPLATE_FIELDS:
                    doc.pop(f, None)
        users_out.append(doc)
        for job in src.jobs.find({"crawled_by": uid}):
            out["jobs_seen"] += 1
            if not _acted_on(job, uid):
                out["jobs_skipped_not_acted_on"] += 1
                continue
            jobs_out.append(
                {k: v for k, v in job.items() if k != "apply_pack_generating"}
            )
            out["jobs_copied"] += 1

    models_out = []
    for row in src.rating_models.find({}):
        out["models"] += 1
        if row.get("is_default"):
            out["models_default_cleared"] += 1
        if _model_problem(row):
            out["models_invalid_shape"] += 1
        elif probe is not None and not probe(row["provider"], row["model"]).get("ok"):
            out["models_rejected_by_provider"] += 1
        models_out.append({**row, "is_default": False})

    # Prices only: model names and USD per 1M tokens. No keys, no user data.
    prices_out = list(src.ai_prices.find({}))
    history_out = list(src.ai_price_history.find({}))
    out["prices"], out["price_history"] = len(prices_out), len(history_out)

    if apply:
        dst.users.create_index("email", unique=True)
        dst.jobs.create_index(
            [("crawled_by", 1), ("url_hash", 1)], unique=True, name="uniq_user_url_hash"
        )
        for coll, docs in (
            ("users", users_out),
            ("jobs", jobs_out),
            ("rating_models", models_out),
            ("ai_prices", prices_out),
            ("ai_price_history", history_out),
        ):
            for d in docs:  # replace by _id: safe to run again
                dst[coll].replace_one({"_id": d["_id"]}, d, upsert=True)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "--apply",
        action="store_true",
        help="write to the target (default is a dry run)",
    )
    ap.add_argument(
        "--probe",
        action="store_true",
        help="also ask each provider whether it knows the model name",
    )
    ap.add_argument("--source-db", default=os.environ.get("MONGO_DB", "jobradar"))
    ap.add_argument("--target-db", default="jobradar_v2")
    ap.add_argument(
        "--uri", default=os.environ.get("MONGO_URI", "mongodb://localhost:27017")
    )
    a = ap.parse_args()
    if a.source_db == a.target_db:
        print("Refusing: source and target are the same database.")
        return 2
    probe = None
    if a.probe:
        from services.ai_models import probe_model

        probe = lambda p, m: asyncio.run(probe_model(p, m))  # noqa: E731
    client = MongoClient(a.uri, serverSelectionTimeoutMS=8000)
    counts = migrate(client, a.source_db, a.target_db, apply=a.apply, probe=probe)
    print(f"source={a.source_db} target={a.target_db}")
    for k, v in counts.items():
        print(f"  {k}: {v}")
    if not a.apply:
        print("Dry run: nothing was written. Add --apply to write.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
