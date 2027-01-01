"""LangSmith tracing helpers. Off unless LANGSMITH_TRACING=true in .env.

LangChain model calls are traced automatically once tracing is on (prompt, answer, tokens,
latency). `trace()` adds the app's own functions as parent spans, so one trace reads
"apply pack > draft > ats > revise > humanize > gate" instead of loose model calls.

Privacy: traces carry ids, model names, token counts, timing and error class names. CV text,
contact details, messages and the user record are never sent. LANGSMITH_SEND_CONTENT=true adds
the model prompts and answers, which hold CV text: for made-up data only.
"""

import os
import re
from typing import Any, Callable

from langsmith import Client, configure, traceable

_SECRET = re.compile(r"(sk-[A-Za-z0-9_\-]{6,}|[A-Za-z0-9_\-]{32,})")


def redact(text: Any, limit: int = 300) -> str:
    """Short, secret-free text for logs, traces and the admin Test model box."""
    return _SECRET.sub("[redacted]", str(text))[:limit]


# An allowlist: a new field or argument stays out of traces until it is named here.
_KEEP = frozenset(
    "_id id user_id job_id provider model purpose operation step part score llm_calls "
    "embedding_calls credits langgraph_node langgraph_step".split()
)
_OPEN = frozenset("user job rating result usage_metadata".split())  # looked into
_ID_LIKE = re.compile(r"[A-Za-z0-9_.:/\-]{1,80}")  # no spaces, no @, no +: never prose
_ERROR_CLASS = re.compile(r"[A-Za-z_][\w.]*(?=\()")


def _safe(d: dict) -> dict:
    """Only ids, model names and counts. Every other key is dropped, never shortened."""
    out = {}
    for k, v in d.items():
        k = str(k)
        if isinstance(v, dict):
            if k in _OPEN and (inner := _safe(v)):
                out[k] = inner
        elif k in _KEEP or k.startswith("ls_") or k.endswith("_tokens"):
            if v is None or isinstance(v, (int, float)):
                out[k] = v
            elif _ID_LIKE.fullmatch(str(v)):
                out[k] = str(v)
    return out


def _mask(d: dict) -> dict:
    """The LangSmith client runs this on inputs, outputs, metadata and {"error": text}. An
    error text can quote the model's answer or the CV, so only its class name stays."""
    if set(d) == {"error"}:
        name = _ERROR_CLASS.match(str(d["error"]))
        return {"error": name.group() if name else "error"}
    return _safe(d)


def _outputs(o: Any) -> dict:
    return _safe(o) if isinstance(o, dict) else {}


def trace(name: str, run_type: str = "chain", **meta: Any) -> Callable:
    """Decorator: a named span that carries ids only, even when content is on. Use this, never
    langsmith's own `traceable`: that one sends every argument whole."""
    return traceable(
        name=name,
        run_type=run_type,  # type: ignore[arg-type]
        metadata=meta or None,
        process_inputs=_safe,
        process_outputs=_outputs,
    )


def make_client(send_content: bool, **kwargs: Any) -> Client:
    """LangChain's own spans (prompts, answers, errors) are masked here, in the client."""
    return Client(
        hide_inputs=False,  # said outright, so a leftover LANGSMITH_HIDE_* changes nothing
        hide_outputs=False,
        hide_metadata=False,
        anonymizer=None if send_content else _mask,
        **kwargs,
    )


def apply_env(settings) -> None:
    """Called once at start-up (main.py). Exports the LangSmith settings the SDK reads and
    installs the masking client. Off really is off: the SDK also obeys older variable names.
    """
    for k in ("TRACING", "TRACING_V2"):
        for prefix in ("LANGSMITH", "LANGCHAIN"):
            os.environ.pop(f"{prefix}_{k}", None)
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
    configure(
        client=make_client(
            settings.langsmith_send_content,
            api_url=settings.langsmith_endpoint or None,
            api_key=settings.langsmith_api_key or None,
        )
    )
