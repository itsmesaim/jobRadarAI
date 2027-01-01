"""LangGraph apply-pack pipeline: draft -> ATS -> (revise -> ATS)* -> humanize.

The revise/ATS loop repeats only while the critic lists fixable (R1/R2) issues, the
round cap (set from the user's credits) is not hit, and each round is making progress.

Node names are the stage ids the UI left rail shows.
"""

from __future__ import annotations

import json
from typing import Any, AsyncIterator, Literal, TypedDict

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

import services.apply_pack as ap
from services import bullet_review, keyword_coverage
from services.roles import originals_for
from services.apply_pack_backstops import humanizer_field_failures, split_ats_issues
from services.prompt_safety import fence
from services.skill_prompts import ats_system_prompt, humanizer_system_prompt


class ApplyPackGraphState(TypedDict, total=False):
    job_header: str
    jd_block: str
    jd_text: str
    master_cv: str
    cv_context: str
    proof: str  # the part of master_cv that proves a skill (no wishes)
    spelling: str
    draft: dict | None
    first_draft: dict | None
    critique: dict | None
    revision: dict | None
    revise_issues: list
    humanizer_brief: list
    user_questions: list
    ats_unaudited: bool
    humanizer_reverted: bool
    humanizer_fallback: (
        str  # "" | "integrity" | "timeout"; integrity = every field reverted
    )
    humanizer_reverted_fields: list  # "summary", "cover", "exp:<company>"
    final_summary: str
    final_experience: list
    final_cover_letter: dict
    final_notes: list
    final_projects: list
    final_skills: list
    ats_fixes: list
    ats_alignment_pct: int
    ats_keywords_matched: list
    ats_keywords_missing: list
    job_title: str
    job_terms: list  # cached JD keywords; empty = use the ATS pass's own
    revise_rounds: int  # revise passes done so far
    prev_issues: list  # issues the last revise pass was asked to fix
    prev_pct: int  # ATS alignment before that pass


def _jd(state: ApplyPackGraphState) -> str:
    return state.get("jd_text") or state.get("jd_block") or ""


def _cv_letter_text(draft: ap.ApplyPackDraft) -> tuple[str, str]:
    return keyword_coverage.cv_text_of(draft), keyword_coverage.letter_text_of(draft)


def _proof(state: ApplyPackGraphState) -> str:
    return state.get("proof") or state.get("master_cv") or ""


def _cfg(config: RunnableConfig) -> dict:
    return dict(config.get("configurable") or {})


def _emit_stage(stage: str) -> None:
    writer = get_stream_writer()
    writer(
        {
            "stage": stage,
            "messages": list(ap.STAGE_FLAVOR.get(stage, [stage])),
        }
    )


async def draft_node(state: ApplyPackGraphState, config: RunnableConfig) -> dict:
    _emit_stage("drafting")
    c = _cfg(config)
    llm = c["llm"]
    kwargs = c["kwargs"]
    usage = c["usage_kwargs"]
    draft_llm = llm.with_structured_output(
        ap.ApplyPackDraft, include_raw=True, method="function_calling", **kwargs
    )
    draft_human = f"""
    {state["job_header"]}

    {state["jd_block"]}

    {state["master_cv"]}
    """.strip()  # the CV goes in once: a JSON copy of it (cv_context) only doubled the input tokens
    draft = await ap._run_structured(
        draft_llm,
        [
            SystemMessage(content=ap.DRAFT_SYSTEM_PROMPT),
            HumanMessage(content=draft_human),
        ],
        step="draft",
        **usage,
    )
    if not draft:
        # The model sometimes answers without the structured result. One automatic
        # retry before the user ever sees an error.
        ap._ap_log("draft returned nothing, one automatic retry")
        draft = await ap._run_structured(
            draft_llm,
            [
                SystemMessage(content=ap.DRAFT_SYSTEM_PROMPT),
                HumanMessage(content=draft_human),
            ],
            step="draft_retry",
            **usage,
        )
    if not draft:
        raise ValueError("Could not generate apply pack. Try again.")
    # Padding is removed before the ATS and humanizer see it, so the humanizer's
    # bullet counts are compared against real bullets only.
    try:
        structured = json.loads(state.get("cv_context") or "{}")
    except ValueError:
        structured = {}
    if structured.get("experience"):
        roles, dropped = bullet_review.enforce(draft.tailored_experience, structured)
        if dropped:
            ap._ap_log(
                f"draft: dropped {len(dropped)} bullets with no master CV source"
            )
        draft = draft.model_copy(update={"tailored_experience": roles})
    # "draft" is overwritten by every revise pass; this keeps the writer's first version.
    return {"draft": draft.model_dump(), "first_draft": draft.model_dump()}


async def ats_node(state: ApplyPackGraphState, config: RunnableConfig) -> dict:
    _emit_stage("screening")
    c = _cfg(config)
    llm = c["llm"]
    kwargs = c["kwargs"]
    usage = c["usage_kwargs"]
    draft = ap.ApplyPackDraft(**(state.get("draft") or {}))
    critique_llm = ap.cold(llm).with_structured_output(
        ap.ATSCritique, include_raw=True, method="function_calling", **kwargs
    )
    critique_human = f"""
    {state["job_header"]}

    {state["jd_block"]}

    {state["master_cv"]}

    DRAFT (written by a separate pass, read it cold):
    {ap._draft_dump(draft)}
    """.strip()
    try:
        critique = await ap._run_structured(
            critique_llm,
            [
                SystemMessage(content=ats_system_prompt(ap.ATS_CRITIQUE_SYSTEM_PROMPT)),
                HumanMessage(content=critique_human),
            ],
            step="ats_critique",
            **usage,
        )
    except Exception as exc:  # a timeout or a provider error: the draft is ready
        if state.get("revise_rounds"):
            # A re-check that times out keeps the first audit; the pack was audited once.
            ap._ap_log(f"ATS re-check failed, keeping the earlier audit: {exc!r}")
            return {"revise_issues": []}
        ap._ap_log(f"ATS failed, shipping draft unaudited: {exc!r}")
        return {
            "critique": {
                "ats_alignment_pct": 0,
                "ats_keywords_matched": [],
                "ats_keywords_missing": [],
                "issues": [],
            },
            "ats_unaudited": True,
            "revise_issues": [],
            "humanizer_brief": [],
            # Not a candidate question - system state. ats_unaudited plus the
            # "ATS screen did not finish" note in humanize_node's ats_fixes already
            # covers this; putting it in user_questions duplicated it under
            # "Needs your input", conflating a system timeout with a real gap.
            "user_questions": [],
        }
    data = critique.model_dump()
    # Terms come from the JD only; matched = really in the draft text (not "in the
    # master CV"). What the model called matched is re-decided here from the text.
    raw_terms = state.get("job_terms") or (
        list(data["ats_keywords_matched"]) + list(data["ats_keywords_missing"])
    )
    groups = keyword_coverage.alt_groups(raw_terms)
    terms = keyword_coverage.only_in_jd(raw_terms, _jd(state))
    try:
        from services.cv_parser import flatten_skills

        own_skills = flatten_skills(
            json.loads(state.get("cv_context") or "{}").get("skills") or []
        )
    except (ValueError, AttributeError):
        own_skills = []
    terms = keyword_coverage.skill_terms(
        terms,
        jd_text=_jd(state),
        title=state.get("job_title") or "",
        own_skills=own_skills,
    )
    terms = keyword_coverage.with_master_skills(terms, _jd(state), own_skills)
    cv_t, letter_t = _cv_letter_text(draft)
    cov = keyword_coverage.coverage(
        terms,
        cv_text=cv_t,
        letter_text=letter_t,
        master_text=_proof(state),
        groups=groups,
    )
    data["ats_keywords_matched"], data["ats_keywords_missing"] = (
        keyword_coverage.split_by_text(terms, cov)
    )
    revise_i, hum_i, user_q = split_ats_issues(data.get("issues") or [])
    # Real in the master CV, missing from the draft: one revise pass fixes it.
    revise_i = list(revise_i) + [
        f"[R2] '{t}' is in MASTER CV but missing from the draft. Add it to a CV bullet "
        "or the skills list where MASTER CV supports it. Do not add it to the cover letter."
        for t in cov["missed_but_in_master"]
    ]
    return {
        "critique": data,
        "ats_unaudited": False,
        "revise_issues": revise_i,
        "humanizer_brief": hum_i,
        "user_questions": user_q,
    }


def _stalled(state: ApplyPackGraphState) -> bool:
    """True when the last revise pass did not help: same issues come back, or no
    fewer issues and no better score. Another round would only burn credits."""
    prev = state.get("prev_issues")
    if not state.get("revise_rounds") or prev is None:
        return False
    now = state.get("revise_issues") or []
    if set(now) == set(prev):
        return True
    pct = int((state.get("critique") or {}).get("ats_alignment_pct") or 0)
    return len(now) >= len(prev) and pct <= int(state.get("prev_pct") or 0)


def _route_after_ats(
    state: ApplyPackGraphState, config: RunnableConfig
) -> Literal["revise", "humanize"]:
    if state.get("ats_unaudited") or not state.get("revise_issues"):
        return "humanize"
    if (state.get("revise_rounds") or 0) >= _max_rounds(config):
        return "humanize"
    if _stalled(state):
        ap._ap_log("revise loop stopped: last round did not improve the CV")
        return "humanize"
    return "revise"


def _route_after_revise(
    state: ApplyPackGraphState, config: RunnableConfig
) -> Literal["ats", "humanize"]:
    # A timed-out revision keeps the prior draft; re-auditing it would repeat itself.
    if not state.get("revision"):
        return "humanize"
    if (state.get("revise_rounds") or 0) < _max_rounds(config):
        return "ats"
    return "humanize"


def _max_rounds(config: RunnableConfig) -> int:
    return max(1, int(_cfg(config).get("max_revise_rounds") or 1))


async def revise_node(state: ApplyPackGraphState, config: RunnableConfig) -> dict:
    _emit_stage("revising")
    c = _cfg(config)
    llm = c["llm"]
    kwargs = c["kwargs"]
    usage = c["usage_kwargs"]
    draft = ap.ApplyPackDraft(**(state.get("draft") or {}))
    issues = state.get("revise_issues") or []
    revision_llm = llm.with_structured_output(
        ap.ApplyPackRevision, include_raw=True, method="function_calling", **kwargs
    )
    revision_human = f"""
    {state["job_header"]}

    {state["jd_block"]}

    {state["master_cv"]}

    ORIGINAL DRAFT:
    {ap._draft_dump(draft)}

    ISSUES FROM ATS SCREEN (R1/R2 only - fix these; do not invent facts):
    {fence("ISSUES", chr(10).join(f"- {issue}" for issue in issues))}
    """.strip()
    try:
        revision = await ap._run_structured(
            revision_llm,
            [
                SystemMessage(content=ap.ATS_REVISION_SYSTEM_PROMPT),
                HumanMessage(content=revision_human),
            ],
            step="revision",
            **usage,
        )
    except Exception as exc:  # a timeout or a provider error: the draft is ready
        ap._ap_log(f"revision failed, using ATS-screened draft: {exc!r}")
        revision = None
    if not revision:
        # 99 = stop looping: the prior draft stays and another pass would repeat the timeout.
        return {"revision": state.get("revision"), "revise_rounds": 99}
    rev = revision.model_dump()
    # Fixes from earlier rounds stay in the list the user sees.
    prior = (state.get("revision") or {}).get("ats_fixes") or []
    rev["ats_fixes"] = list(prior) + list(rev.get("ats_fixes") or [])
    return {
        "revision": rev,
        "draft": {k: v for k, v in rev.items() if k != "ats_fixes"},
        "revise_rounds": (state.get("revise_rounds") or 0) + 1,
        "prev_issues": list(issues),
        "prev_pct": int((state.get("critique") or {}).get("ats_alignment_pct") or 0),
    }


class _HumanizerPass(BaseModel):
    """Rewrites wording only; same shape as draft body fields we ship."""

    tailored_summary: str
    tailored_experience: list[ap.TailoredRole]
    cover_letter: ap.CoverLetterParts
    selected_projects: list[ap.SelectedProject] = Field(default_factory=list)
    still_ai_notes: list[str] = Field(default_factory=list)


async def humanize_node(state: ApplyPackGraphState, config: RunnableConfig) -> dict:
    """Resume-humanizer skill: strip AI tells, keep MASTER CV facts."""
    _emit_stage("humanize")
    draft = ap.ApplyPackDraft(**(state.get("draft") or {}))
    critique = state.get("critique") or {}
    revision = state.get("revision")
    unaudited = bool(state.get("ats_unaudited"))
    user_questions = list(state.get("user_questions") or [])
    if revision:
        base = ap.ApplyPackRevision(**revision)
        ats_fixes = list(base.ats_fixes)
        notes = list(base.honest_notes)
        projects = [p.model_dump() for p in base.selected_projects]
        skills = [s.model_dump() for s in base.selected_skills]
    else:
        base = draft
        if unaudited:
            ats_fixes = ["The ATS screen did not finish; pack marked unaudited."]
        elif state.get("revise_issues"):
            ats_fixes = ["Revision skipped or not finished; kept the first draft."]
        else:
            ats_fixes = ["ATS screen found nothing to fix."]
        notes = list(draft.honest_notes)
        projects = [p.model_dump() for p in draft.selected_projects]
        skills = [s.model_dump() for s in draft.selected_skills]

    if user_questions:
        notes = list(notes) + [f"Needs your input: {q}" for q in user_questions[:8]]

    pre = {
        "tailored_summary": base.tailored_summary,
        "tailored_experience": [
            r.model_dump() if hasattr(r, "model_dump") else r
            for r in base.tailored_experience
        ],
        "cover_letter": (
            base.cover_letter.model_dump()
            if hasattr(base.cover_letter, "model_dump")
            else base.cover_letter
        ),
        "selected_projects": projects,
    }

    c = _cfg(config)
    humanize_llm = c["llm"].with_structured_output(
        _HumanizerPass, include_raw=True, method="function_calling", **c["kwargs"]
    )
    brief = state.get("humanizer_brief") or []
    # JD terms the draft already uses: the humanizer must keep them as written.
    keep_terms = [] if unaudited else list(critique.get("ats_keywords_matched") or [])
    human = f"""
{fence("MASTER_CV", state.get("master_cv") or "")}

{fence("DRAFT", ap._draft_dump(base))}

BRIEF (R3 / humanizer-owned ATS items - fix wording only):
{chr(10).join(f"- {i}" for i in brief) or "- (none)"}

KEEP_TERMS (keep each one exactly as written wherever the summary, experience bullets or project bullets use it; the cover letter may drop one that does not fit):
{chr(10).join(f"- {t}" for t in keep_terms) or "- (none)"}

Rewrite summary, experience bullets, project bullets (selected_projects, same names and bullet counts), and cover letter so they sound human. Leave the skills list alone.
Keep every fact, metric, tool, company, and bullet count from DRAFT / MASTER_CV.
No em dashes. No invented experience. Cover letter: first person, no gaps or missing skills, specific close.
{state.get("spelling") or ""}
""".strip()

    polished = None
    fallback = ""
    try:
        polished = await ap._run_structured(
            humanize_llm,
            [
                SystemMessage(content=humanizer_system_prompt()),
                HumanMessage(content=human),
            ],
            step="humanize",
            **c["usage_kwargs"],
        )
    except Exception as exc:  # a timeout or a provider error: the draft is ready
        # logged only; the user is not shown fallback text
        fallback = "timeout" if ap._is_llm_timeout(exc) else "error"
        ap._ap_log(f"humanize failed ({fallback}), shipping prior draft: {exc!r}")

    # Field by field: a field that fails its check keeps its pre-humanize text,
    # the others keep the humanized text.
    final_summary = pre["tailored_summary"]
    final_experience = pre["tailored_experience"]
    final_cover = pre["cover_letter"]
    reverted_fields: list[str] = []
    if polished:
        after = {
            "tailored_summary": polished.tailored_summary,
            "tailored_experience": [
                r.model_dump() for r in polished.tailored_experience
            ],
            "cover_letter": polished.cover_letter.model_dump(),
            "selected_projects": [p.model_dump() for p in polished.selected_projects],
        }
        fails = humanizer_field_failures(pre, after, keep_terms)
        bad_all_exp = "exp:*" in fails
        new_roles = originals_for(
            pre["tailored_experience"], after["tailored_experience"]
        )
        accepted = 0
        if "summary" in fails:
            reverted_fields.append("summary")
        else:
            final_summary, accepted = after["tailored_summary"], accepted + 1
        merged = []
        for role, new in zip(pre["tailored_experience"], new_roles):
            key = f"exp:{role['company']}"
            if bad_all_exp or key in fails or not new:
                reverted_fields.append(key)
                merged.append(role)
            else:
                merged.append({**role, "bullets": new["bullets"]})
                accepted += 1
        final_experience = merged
        after_proj = {p["name"]: p for p in after["selected_projects"]}
        merged_projects = []
        for proj in projects:
            key = f"proj:{proj['name']}"
            if key in fails or proj["name"] not in after_proj:
                reverted_fields.append(key)
                merged_projects.append(proj)
            else:
                merged_projects.append(
                    {**proj, "bullets": after_proj[proj["name"]]["bullets"]}
                )
                accepted += 1
        projects = merged_projects
        if "cover" in fails:
            reverted_fields.append("cover")
        else:
            final_cover, accepted = after["cover_letter"], accepted + 1
        if reverted_fields:
            ap._ap_log(
                "humanizer reverted fields: "
                + "; ".join(f"{k}: {v[:3]}" for k, v in fails.items())
            )
        if accepted == 0:
            fallback = "integrity"  # logged only; the user is not shown fallback text
        else:
            # still_ai_notes are developer hints ("bullet 2 still generic"), not facts
            # about the candidate: logged, never shown to the user.
            if polished.still_ai_notes:
                ap._ap_log(f"humanizer still_ai_notes: {polished.still_ai_notes[:5]}")
            ats_fixes = list(ats_fixes) + ["Wording pass applied (AI-tell strip)."]

    # Keyword numbers come from the text that ships, not from the pre-humanize ATS pass.
    terms = list(critique.get("ats_keywords_matched") or []) + list(
        critique.get("ats_keywords_missing") or []
    )
    final_obj = ap.ApplyPackDraft(
        tailored_summary=final_summary,
        tailored_experience=final_experience,
        cover_letter=final_cover,
        selected_projects=[ap.SelectedProject(**p) for p in projects],
        selected_skills=base.selected_skills,
    )
    cv_t, letter_t = _cv_letter_text(final_obj)
    cov = keyword_coverage.coverage(
        terms,
        cv_text=cv_t,
        letter_text=letter_t,
        master_text=_proof(state),
    )
    matched, missing = keyword_coverage.split_by_text(terms, cov)

    return {
        "final_notes": notes,
        "final_projects": projects,
        "final_skills": skills,
        "ats_fixes": ats_fixes,
        "ats_alignment_pct": int(critique.get("ats_alignment_pct") or 0),
        "ats_keywords_matched": matched if terms else [],
        "ats_keywords_missing": missing if terms else [],
        "humanizer_reverted": bool(reverted_fields),
        "humanizer_reverted_fields": reverted_fields,
        "humanizer_fallback": fallback,
        "user_questions": user_questions,
        "ats_unaudited": unaudited,
        "final_summary": final_summary,
        "final_experience": [
            r.model_dump() if hasattr(r, "model_dump") else r for r in final_experience
        ],
        "final_cover_letter": (
            final_cover.model_dump()
            if hasattr(final_cover, "model_dump")
            else final_cover
        ),
    }


def build_apply_pack_graph():
    g = StateGraph(ApplyPackGraphState)
    g.add_node("draft", draft_node)
    g.add_node("ats", ats_node)
    g.add_node("revise", revise_node)
    g.add_node("humanize", humanize_node)
    g.add_edge(START, "draft")
    g.add_edge("draft", "ats")
    g.add_conditional_edges(
        "ats",
        _route_after_ats,
        {"revise": "revise", "humanize": "humanize"},
    )
    g.add_conditional_edges(
        "revise",
        _route_after_revise,
        {"ats": "ats", "humanize": "humanize"},
    )
    g.add_edge("humanize", END)
    return g.compile()


_GRAPH = None


def get_apply_pack_graph():
    global _GRAPH
    if _GRAPH is None:
        _GRAPH = build_apply_pack_graph()
    return _GRAPH


async def stream_apply_pack_graph(
    *,
    job_header: str,
    jd_block: str,
    master_cv: str,
    cv_context: str,
    llm: Any,
    kwargs: dict,
    usage_kwargs: dict,
    jd_text: str = "",
    job_title: str = "",
    proof: str = "",
    spelling: str = "",
    max_revise_rounds: int = 1,
    job_terms: list | None = None,
) -> AsyncIterator[tuple[str, dict]]:
    """Yields ("stage", {...}) then ("graph_done", final_state)."""
    graph = get_apply_pack_graph()
    initial: ApplyPackGraphState = {
        "job_header": job_header,
        "jd_block": jd_block,
        "jd_text": jd_text,
        "job_title": job_title,
        "job_terms": job_terms or [],
        "master_cv": master_cv,
        "cv_context": cv_context,
        "proof": proof,
        "spelling": spelling,
        "draft": None,
        "critique": None,
        "revision": None,
        "revise_issues": [],
        "humanizer_brief": [],
        "user_questions": [],
        "ats_unaudited": False,
        "humanizer_reverted": False,
        "humanizer_fallback": "",
        "humanizer_reverted_fields": [],
        "revise_rounds": 0,
    }
    config = {
        "configurable": {
            "llm": llm,
            "kwargs": kwargs,
            "usage_kwargs": usage_kwargs,
            "max_revise_rounds": max_revise_rounds,
        }
    }
    final: ApplyPackGraphState | None = None
    async for mode, chunk in graph.astream(
        initial, config=config, stream_mode=["custom", "values"]
    ):
        if mode == "custom":
            yield "stage", chunk
        elif mode == "values":
            final = chunk
    if not final or not final.get("final_summary"):
        raise ValueError("Apply pack graph finished with no content.")
    yield "graph_done", dict(final)
