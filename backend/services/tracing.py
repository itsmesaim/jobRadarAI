"""LangSmith tracing helpers. Off unless LANGSMITH_TRACING=true in .env.

LangChain model calls are traced automatically once tracing is on (prompt, answer, tokens,
latency). `trace()` adds the app's own functions as parent spans, so one trace reads
"apply pack > draft > ats > revise > humanize > gate" instead of loose model calls.

Privacy: user documents are never sent whole. Inputs are scrubbed to ids, key names and short
text. Set LANGSMITH_HIDE_IO=true to hide the model prompts and answers as well (use this for
real user data; the traces then show timing, tokens, errors and structure only).
"""

import os
import re
from typing import Any, Callable

from langsmith import traceable

_SECRET = re.compile(r"(sk-[A-Za-z0-9_\-]{6,}|[A-Za-z0-9_\-]{32,})")


def redact(text: Any, limit: int = 300) -> str:
    """Short, secret-free text for logs, traces and the admin Test model box."""
    return _SECRET.sub("[redacted]", str(text))[:limit]


def _scrub(v: Any, depth: int = 0) -> Any:
    if isinstance(v, dict):
        if depth >= 1:
            return {"_keys": sorted(map(str, v))[:15]}
        out = {"_id": str(v.get("_id", ""))[:24]} if "_id" in v else {}
        out.update(
            {
                k: _scrub(x, depth + 1)
                for k, x in v.items()
                if k
                in (
                    "title",
                    "company",
                    "score",
                    "provider",
                    "model",
                    "purpose",
                    "step",
                    "part",
                )
            }
        )
        out["_keys"] = sorted(map(str, v))[:15]
        return out
    if isinstance(v, (list, tuple)):
        return {"_len": len(v)}
    if isinstance(v, str):
        return redact(v, 200)
    if isinstance(v, (int, float, bool)) or v is None:
        return v
    return f"<{type(v).__name__}>"


def _inputs(d: dict) -> dict:
    return {
        k: _scrub(v)
        for k, v in d.items()
        if k not in ("self", "llm", "structured_llm", "make")
    }


def _outputs(o: Any) -> Any:
    return _scrub(o) if isinstance(o, dict) else {"result": _scrub(o)}


def trace(name: str, run_type: str = "chain", **meta: Any) -> Callable:
    """Decorator: a named span with scrubbed inputs. A no-op cost when tracing is off."""
    return traceable(
        name=name,
        run_type=run_type,  # type: ignore[arg-type]
        metadata=meta or None,
        process_inputs=_inputs,
        process_outputs=_outputs,
    )


def apply_env(settings) -> None:
    """Called once at start-up (main.py). Exports the LangSmith settings the SDK reads."""
    if not settings.langsmith_tracing:
        return
    pairs = {
        "TRACING": "true",
        "ENDPOINT": settings.langsmith_endpoint,
        "API_KEY": settings.langsmith_api_key,
        "PROJECT": settings.langsmith_project,
    }
    for k, v in pairs.items():
        if v:
            os.environ[f"LANGSMITH_{k}"] = v
            os.environ[f"LANGCHAIN_{'TRACING_V2' if k == 'TRACING' else k}"] = v
    if getattr(settings, "langsmith_hide_io", False):
        os.environ["LANGSMITH_HIDE_INPUTS"] = os.environ["LANGSMITH_HIDE_OUTPUTS"] = (
            "true"
        )
