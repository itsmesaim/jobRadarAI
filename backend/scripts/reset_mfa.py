"""Emergency reset of one account's two-step sign-in. Run on the server, with shell access only.

    cd backend
    uv run python scripts/reset_mfa.py someone@example.com --confirm

What it does to that one account: turns MFA off, deletes the encrypted secret and every recovery
code, and raises token_version so every session and pending login stops working. The person then
signs in with their password and sets MFA up again. (An admin is sent to the setup page first.)

It never reads the secret, so it works when MFA_ENCRYPTION_KEY is missing or wrong. It is not an
HTTP route and nothing in the app imports it. Without --confirm it only says what it would do.
Output is one line and never contains a secret or a code. The action is written to the
mfa_reset_log collection (who is the OS user, which account id, when).
"""

import argparse
import getpass
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from pymongo import MongoClient  # noqa: E402


def reset_mfa(db, email: str) -> bool:
    """True if an account was found and reset. `db` is a pymongo Database."""
    user = db.users.find_one({"email": email.strip().lower()}, {"token_version": 1})
    if not user:
        return False
    db.users.update_one(
        {"_id": user["_id"]},
        {
            "$unset": {"mfa": "", "mfa_pending": ""},
            "$set": {"token_version": int(user.get("token_version", 1) or 1) + 1},
        },
    )
    db.mfa_reset_log.insert_one(
        {
            "user_id": str(user["_id"]),
            "at": datetime.now(timezone.utc),
            "os_user": getpass.getuser(),
        }
    )
    return True


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("email")
    ap.add_argument(
        "--confirm", action="store_true", help="required, or nothing is changed"
    )
    ap.add_argument("--db", default=None, help="database name (default MONGO_DB)")
    a = ap.parse_args()
    if not a.confirm:
        print(
            "Not done: add --confirm to really reset two-step sign-in for that account."
        )
        return 2
    from config import settings

    client = MongoClient(settings.mongo_uri, serverSelectionTimeoutMS=8000)
    ok = reset_mfa(client[a.db or settings.mongo_db], a.email)
    print(
        "MFA reset done for that account."
        if ok
        else "No account with that email. Nothing changed."
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
