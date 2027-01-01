"""
Tidies user-written free text (about_me, rating feedback) before it's stored,
so downstream LLM calls (rating, calibration) get clean prose instead of
typos/fragments. Falls back to the raw text on any LLM failure - a save must
never fail because cleanup did.
"""

import re
from difflib import get_close_matches

from langchain_core.messages import HumanMessage, SystemMessage

from config import settings
from services.prompt_safety import fence
from services.ai_models import env_llm
from services.ai_usage import record_from_llm_response
from services.llm import get_llm, text_of
from services.apply_pack_backstops import _facts
from services.claim_check import _numbers

SYSTEM_PROMPT = """
Rewrite the user's text into clear, well-formed sentences for the given purpose.

Rules:
- Preserve all factual content and intent - never invent or add anything.
- Fix grammar, spelling, and awkward phrasing only.
- Keep the language of the text. Never translate.
- Return ONLY the rewritten text, no preamble, no quotes, no markdown.
""".strip()


def _added(raw: str, cleaned: str) -> list[str]:
    """Numbers and names in the rewrite that the user did not write. A typo put right
    ("pyhton") or a name joined up ("fast api") is not new.
    ponytail: an added fact in plain words is not seen; /notes/tidy shows a preview."""
    words = re.findall(r"[a-z0-9+#]+", raw.lower())
    squashed = "".join(words)
    new = _numbers(cleaned) - _numbers(raw)
    for name in _facts(cleaned)[1]:
        bare = re.sub(r"[^a-z0-9+#]", "", name)
        known = bare in words or (len(bare) > 3 and bare in squashed)
        if bare and not known and not get_close_matches(bare, words, 1, 0.75):
            new.add(name)
    return sorted(new)


async def clean_candidate_text(
    raw: str, purpose: str, user_id: str | None = None
) -> str:
    raw = raw.strip()
    if not raw:
        return raw

    messages = [
        SystemMessage(content=SYSTEM_PROMPT),
        HumanMessage(content=f"Purpose: {purpose}\n\n{fence('TEXT', raw)}"),
    ]
    try:
        llm = await env_llm(get_llm)
        response = await llm.ainvoke(messages)
        if user_id:
            model = getattr(
                llm, "model", getattr(llm, "model_name", settings.openai_model)
            )
            await record_from_llm_response(
                user_id,
                response,
                operation="text_cleanup",
                provider=settings.llm_provider,
                model=str(model or "unknown"),
            )
        cleaned = text_of(response)
        return cleaned if cleaned and not _added(raw, cleaned) else raw
    except Exception:
        return raw
