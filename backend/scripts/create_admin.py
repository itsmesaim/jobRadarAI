"""Create the admin account. Public sign-up refuses ADMIN_EMAIL, so it is made here, with
shell access. Only needed on a new server: an existing admin account keeps working.

    cd backend
    uv run python scripts/create_admin.py

It asks for a password. An account that already exists is left alone. Sign in afterwards and
set up two-step sign-in, which the admin account requires.
"""

import asyncio
import getpass
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from config import settings  # noqa: E402
from core.security import hash_password  # noqa: E402
from database import (
    close_mongo_connection,
    connect_to_mongo,
    get_database,
)  # noqa: E402


async def create_admin(db, email: str, name: str, password: str) -> bool:
    """False when the account is there already."""
    email = email.strip().lower()
    if await db.users.find_one({"email": email}, {"_id": 1}):
        return False
    now = datetime.now(timezone.utc)
    await db.users.insert_one(
        {
            "name": name,
            "email": email,
            "password_hash": hash_password(password),
            "token_version": 1,
            "created_at": now,
            "privacy_accepted_at": now,
        }
    )
    return True


async def main() -> None:
    email = (settings.admin_email or "").strip()
    if not email:
        sys.exit("ADMIN_EMAIL is not set.")
    password = getpass.getpass("Password for the admin account: ")
    if not 8 <= len(password.encode()) <= 72:
        sys.exit("Use 8 to 72 characters.")
    if password != getpass.getpass("Again: "):
        sys.exit("The passwords differ.")
    await connect_to_mongo()
    try:
        made = await create_admin(get_database(), email, "Admin", password)
    finally:
        await close_mongo_connection()
    print("Admin account created." if made else "It exists already. Nothing changed.")


if __name__ == "__main__":
    asyncio.run(main())
