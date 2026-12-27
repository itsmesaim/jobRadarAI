"""Shared bits for the RAG evals: path setup, result log, pretty percent."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))
# Evals never send traces, whatever backend/.env says.
os.environ["LANGSMITH_TRACING"] = os.environ["LANGCHAIN_TRACING_V2"] = "false"
LOG = BACKEND.parent / "eval_results" / "history.jsonl"


def pct(a: int, b: int) -> str:
    return f"{a}/{b} = {100 * a / b:.0f}%" if b else "n/a"


def log_run(name: str, metrics: dict, mode: str = "") -> None:
    """Append one line per run so a prompt/threshold change can be compared with the last run."""
    try:
        rev = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], cwd=BACKEND, text=True
        ).strip()
    except Exception:
        rev = ""
    LOG.parent.mkdir(exist_ok=True)
    with LOG.open("a") as f:
        f.write(
            json.dumps(
                {
                    "eval": name,
                    "mode": mode,
                    "rev": rev,
                    "ts": int(time.time()),
                    **metrics,
                }
            )
            + "\n"
        )
