"""Process facts for the admin dashboard."""

import logging
import subprocess
from datetime import datetime, timezone
from pathlib import Path

STARTED_AT = datetime.now(timezone.utc)


def read_commits(folder: Path, count: int = 5) -> list[dict]:
    """The newest commits in `folder`, newest first. Empty when it is not a git checkout."""
    try:
        out = subprocess.run(
            [
                "git",
                # the server may run as another user than the one who owns the files
                "-c",
                f"safe.directory={folder}",
                "log",
                f"-{count}",
                "--format=%h%x1f%s%x1f%cI",
            ],
            cwd=folder,
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        logging.getLogger(__name__).info("no git history, commit not shown")
        return []
    return [
        dict(zip(("hash", "subject", "at"), line.split("\x1f")))
        for line in out.splitlines()
    ]


# Read once at start: this is the code that runs, whatever is pulled later.
COMMITS = read_commits(Path(__file__).resolve().parents[2])


def uptime_seconds() -> int:
    return int((datetime.now(timezone.utc) - STARTED_AT).total_seconds())
