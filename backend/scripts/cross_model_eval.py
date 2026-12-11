"""Measure real token use per step on several models. Costs API credits, made-up data only.

    cd backend && uv run python scripts/cross_model_eval.py [--runs 2] [--budget 2] [--price provider/model=in,out] tier=provider/model ...
    e.g.  cheap=openai/gpt-5.4-nano mid=openai/gpt-5.4-mini pro=openai/gpt-5.4

Runs the pack fixture cases, one rating and three chat questions per model. Every model call
is counted from the provider's own usage numbers (the same ones billing uses). Writes
eval_results/cross_model_<date>.json at the repo root: tokens per step and per operation
(means over the runs), and a USD cost only for models that have a price set in PRICES_FILE
or on the command line. No database, no user account. Never prints a key.
"""

import argparse
import asyncio
import json
import statistics
import time
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

sys.path.insert(0, ".")

import services.ai_usage as ai_usage
import services.apply_pack as ap
import services.job_chat as jc
import services.rating as rating_mod
from services import ai_events, chat_routing
from services.ai_models import ModelFallbackLLM, PickedModel
from services.pack_quality import check_pack
from services.llm import get_rating_llm
from tests.fixtures.pack_cases import CASES

JD = (
    "Backend Engineer, Acme Billing (Dublin, hybrid). We run FastAPI and PostgreSQL, deploy with Docker "
    "and Kubernetes on AWS. You will own the invoicing and payments services, write automated tests, review "
    "pull requests, and work with support on billing errors and customer corrections. Required: 3+ years of "
    "Python, FastAPI or a similar framework, PostgreSQL, REST API design, Git, CI/CD. Preferred: Kubernetes, "
    "Terraform, event-driven systems, experience with payment providers. About the team: eight engineers, "
    "two product managers, weekly releases, on-call one week in eight, mentoring for juniors. What we offer: "
    "salary EUR 60,000 to 80,000, 25 days leave, learning budget, private health cover, pension match. "
    "How we work: small services with clear owners, written design notes, blameless reviews after incidents. "
) * 3  # about 3k characters, like a typical posting

CHAT = [
    "Why did I get this score and what is my biggest gap?",
    "What should I prepare for a technical interview for this role?",
    "How should I explain not having Kubernetes experience?",
]

# Mean tokens for one run (2 packs, 1 rating, 3 chat answers) from eval_results/cross_model_2026-12-09.json.
# Used only for the cost estimate before a run. Reasoning models can write far more, so output is x3.
EST_RUN_IN, EST_RUN_OUT, EST_OUT_SAFETY = 41_000, 6_400, 3


class Spy:
    def __init__(self, sink=None):
        self.rows: list[dict] = []
        self.sink = sink

    async def __call__(
        self,
        user_id,
        *,
        operation,
        provider,
        model,
        prompt_tokens=0,
        completion_tokens=0,
        embedding_tokens=0,
        **kw,
    ):
        self.rows.append(
            {"op": operation, "prompt": prompt_tokens, "completion": completion_tokens}
        )
        if self.sink is not None:
            self.sink["prompt"] += prompt_tokens
            self.sink["completion"] += completion_tokens


def classify(exc_or_text) -> str:
    t = str(exc_or_text).lower()
    if "timed out" in t or "timeout" in t:
        return "timeout"
    if "429" in t or "rate limit" in t or "rate_limit" in t or "too many requests" in t:
        return "rate_limit"
    if (
        "model" in t
        and (
            "not found" in t
            or "invalid" in t
            or "does not exist" in t
            or "unknown" in t
        )
    ) or "404" in t:
        return "invalid_model"
    if "could not generate apply pack" in t or "finished with no content" in t:
        return "empty_draft"
    if "field required" in t or "missing" in t:
        return "missing_fields"
    if "validation error" in t or "parse" in t or "json" in t:
        return "parse_error"
    if "401" in t or "403" in t or "authentication" in t or "api key" in t:
        return "auth"
    return "other"


class Probe:
    """Wraps a structured-output runnable: records latency and why a structured answer was bad."""

    def __init__(self, inner, rec, step):
        self.inner, self.rec, self.step = inner, rec, step

    async def ainvoke(self, messages, *a, **k):
        t0 = time.monotonic()
        try:
            r = await self.inner.ainvoke(messages, *a, **k)
        except Exception as e:
            self.rec["latency"].append(time.monotonic() - t0)
            self.rec["failures"].append(
                {
                    "step": self.step,
                    "kind": classify(e),
                    "detail": f"{type(e).__name__}: {str(e)[:240]}",
                }
            )
            raise
        self.rec["latency"].append(time.monotonic() - t0)
        if isinstance(r, dict):
            pe = r.get("parsing_error")
            if pe:
                kind = classify(pe)
                self.rec["failures"].append(
                    {
                        "step": self.step,
                        "kind": (
                            kind
                            if kind in ("missing_fields", "parse_error")
                            else "parse_error"
                        ),
                        "detail": f"{type(pe).__name__}: {str(pe)[:240]}",
                    }
                )
            elif r.get("parsed") is None:
                self.rec["failures"].append(
                    {
                        "step": self.step,
                        "kind": "no_structured_output",
                        "detail": "model answered without the structured result",
                    }
                )
        return r


def _wire(llm, provider, model, spy, rec):
    async def pick(user, purpose, make):
        return PickedModel(ModelFallbackLLM(llm, None, purpose), provider, model)

    async def brief(*a, **k):
        return ""

    async def no_emb(*a, **k):
        return None

    async def no_event(*a, **k):
        return None

    async def no_config():
        return {"enabled": False}

    orig = _wire.orig_structured

    async def probed(structured_llm, messages, **kw):
        return await orig(
            Probe(structured_llm, rec, kw.get("step", "?")), messages, **kw
        )

    ap.pick_llm = jc.pick_llm = rating_mod.pick_llm = pick
    ap._run_structured = probed
    ap.generate_job_brief = brief
    rating_mod._get_jd_embedding = no_emb
    ai_events.log_event = no_event
    chat_routing.get_config = no_config
    ai_usage.record_ai_usage = spy


_wire.orig_structured = ap._run_structured


def _sum(rows):
    out = defaultdict(lambda: {"calls": 0, "prompt": 0, "completion": 0})
    for r in rows:
        o = out[r["op"]]
        o["calls"] += 1
        o["prompt"] += r["prompt"]
        o["completion"] += r["completion"]
    return out


async def one_run(provider: str, model: str, rec: dict, tally: dict) -> dict:
    llm = get_rating_llm(provider=provider, model=model)
    result: dict = {"pack": [], "rating": [], "chat": [], "pack_sequence": []}

    async def guarded(label, coro_fn):
        """One retry for a rate limit or invalid-model answer, then record the failure."""
        for attempt in (1, 2):
            try:
                return await coro_fn()
            except Exception as e:
                kind = classify(e)
                if kind in ("rate_limit", "invalid_model") and attempt == 1:
                    await asyncio.sleep(8)
                    continue
                rec["failures"].append(
                    {
                        "step": label,
                        "kind": kind,
                        "detail": f"{type(e).__name__}: {str(e)[:240]}",
                    }
                )
                return None

    for make in CASES:
        case = make()
        spy = Spy(tally)
        _wire(llm, provider, model, spy, rec)
        user = {
            "_id": "eval",
            "cv": {"structured": {**case["structured"], "name": "Eval"}},
        }
        job = {"_id": "j", "title": case["name"], "company": "Acme", "full_text": JD}
        done = {}

        async def run_pack():
            async for kind, data in ap.generate_apply_pack_stream(
                job, user, {"score": 8, "matched_strengths": []}
            ):
                if kind == "done":
                    done["d"] = data

        t0 = time.monotonic()
        await guarded("pack", run_pack)
        rec["pack_seconds"].append(round(time.monotonic() - t0, 1))
        if "d" in done:
            # The pack's own quality gate (check_pack, auto-fix, one retry) reports what the model
            # got wrong before and after repair. "pass" = nothing wrong in the shipped pack.
            q = (done["d"].get("ats") or {}).get("quality") or {}
            before, after = list(q.get("before", [])), list(q.get("after", []))
            rec["gate"].append(
                {
                    "case": case["name"],
                    "pass": not after,
                    "raw_pass": not before,
                    "before": before[:5],
                    "after": after[:5],
                    "retries": q.get("retries", 0),
                }
            )
        else:
            rec["gate"].append(
                {
                    "case": case["name"],
                    "pass": False,
                    "raw_pass": False,
                    "before": ["no pack produced"],
                    "after": ["no pack produced"],
                    "retries": 0,
                }
            )
        result["pack"].append(_sum(spy.rows))
        result["pack_sequence"].append(spy.rows)
    case = CASES[0]()
    user = {"_id": "eval", "cv": {"structured": {**case["structured"], "name": "Eval"}}}
    job = {
        "_id": "64b000000000000000000001",
        "title": "Backend Engineer",
        "company": "Acme",
        "full_text": JD,
        "jd_chunks": [],
    }
    spy = Spy(tally)
    _wire(llm, provider, model, spy, rec)
    r = await guarded("rating", lambda: rating_mod.rate_job_for_user(job, user))
    result["rating"].append(_sum(spy.rows))
    result["rating_score"] = (r or {}).get("score")
    if r is not None and r.get("error"):
        rec["failures"].append(
            {
                "step": "rating",
                "kind": classify(r["error"]),
                "detail": str(r["error"])[:240],
            }
        )
    for msg in CHAT:
        spy = Spy(tally)
        _wire(llm, provider, model, spy, rec)
        await guarded(
            "chat",
            lambda: jc.reply_to_job_chat(
                job=job,
                user=user,
                rating={
                    "score": 8,
                    "matched_strengths": ["Python"],
                    "gaps": ["Kubernetes"],
                },
                message=msg,
            ),
        )
        result["chat"].append(_sum(spy.rows))
    return result


async def probe_model(provider: str, model: str) -> tuple[bool, str]:
    """One tiny call. Invalid model or 429 is tried once more, then the model is blocked."""
    last = ""
    for _ in (1, 2):
        try:
            llm = get_rating_llm(provider=provider, model=model)
            await asyncio.wait_for(llm.ainvoke("Reply with the word ok."), timeout=60)
            return True, ""
        except Exception as e:
            last = f"{classify(e)}: {type(e).__name__}: {str(e)[:200]}"
            if classify(e) not in ("rate_limit", "invalid_model"):
                return False, last
            await asyncio.sleep(10)
    return False, last


def _mean_ops(per_run_ops: list[dict]) -> dict:
    """Mean per operation over every sample (a sample = one pack, one rating, one chat answer)."""
    ops = sorted({k for s in per_run_ops for k in s})
    out = {}
    for op in ops:
        rows = [s[op] for s in per_run_ops if op in s]
        out[op] = {
            "calls_mean": round(statistics.mean(r["calls"] for r in rows), 2),
            "prompt_mean": round(statistics.mean(r["prompt"] for r in rows)),
            "completion_mean": round(statistics.mean(r["completion"] for r in rows)),
        }
    return out


def _total(samples: list[dict]) -> dict:
    tot = [
        {
            "prompt": sum(v["prompt"] for v in s.values()),
            "completion": sum(v["completion"] for v in s.values()),
            "calls": sum(v["calls"] for v in s.values()),
        }
        for s in samples
    ]
    return {
        "samples": len(tot),
        "prompt_mean": round(statistics.mean(t["prompt"] for t in tot)),
        "completion_mean": round(statistics.mean(t["completion"] for t in tot)),
        "calls_mean": round(statistics.mean(t["calls"] for t in tot), 2),
    }


async def main() -> None:
    ap_ = argparse.ArgumentParser()
    ap_.add_argument("--runs", type=int, default=2)
    ap_.add_argument(
        "--budget", type=float, default=2.0, help="hard USD cap for the whole run"
    )
    ap_.add_argument(
        "--price",
        action="append",
        default=[],
        help="provider/model=in,out  (USD per 1M tokens)",
    )
    ap_.add_argument("--estimate-only", action="store_true")
    ap_.add_argument(
        "--out", default="cross_model", help="file name stem inside eval_results/"
    )
    ap_.add_argument("models", nargs="+", help="tier=provider/model")
    a = ap_.parse_args()
    prices = {}
    for p in a.price:
        k, _, v = p.partition("=")
        i, _, o = v.partition(",")
        prices[k] = (float(i), float(o))

    def rate(provider, model):
        return prices.get(
            f"{provider}/{model}", (5.0, 30.0)
        )  # unpriced: the app's fallback rate

    def est(provider, model):
        pi, po = rate(provider, model)
        return a.runs * (EST_RUN_IN * pi + EST_RUN_OUT * EST_OUT_SAFETY * po) / 1e6

    specs = []
    for spec in a.models:
        tier, _, pm = spec.partition("=")
        provider, _, model = pm.partition("/")
        specs.append((tier, provider, model))
    total_est = sum(est(p, m) for _, p, m in specs)
    print(
        f"ESTIMATE for {len(specs)} models x {a.runs} runs: up to ${total_est:.2f} (budget ${a.budget:.2f})",
        flush=True,
    )
    for t, p, m in specs:
        print(
            f"  {t} {p}/{m}: up to ${est(p, m):.3f}"
            + ("" if f"{p}/{m}" in prices else "  (no price given, fallback rate)")
        )
    if a.estimate_only:
        return

    report = {
        "date": str(date.today()),
        "runs": a.runs,
        "budget_usd": a.budget,
        "models": {},
    }
    spent = 0.0
    for tier, provider, model in specs:
        pi, po = rate(provider, model)
        entry = {
            "tier": tier,
            "provider": provider,
            "model": model,
            "price_per_m_unverified": prices.get(f"{provider}/{model}"),
        }
        key = f"{tier}:{provider}/{model}"
        if spent >= a.budget:
            entry["status"] = "skipped_budget"
            report["models"][key] = entry
            continue
        ok, why = await probe_model(provider, model)
        if not ok:
            entry.update(status="blocked", reason=why)
            report["models"][key] = entry
            print(f"{key} BLOCKED: {why}", flush=True)
            continue
        rec = {"failures": [], "latency": [], "gate": [], "pack_seconds": []}
        tally = {"prompt": 0, "completion": 0}
        samples = {"pack": [], "rating": [], "chat": []}
        scores = []
        stopped = False
        for i in range(a.runs):
            nxt = (EST_RUN_IN * pi + EST_RUN_OUT * po) / 1e6
            if spent + nxt > a.budget:
                stopped = True
                break
            print(f"{key} run {i + 1}/{a.runs}", flush=True)
            before = dict(tally)
            r = await one_run(provider, model, rec, tally)
            spent += (
                (tally["prompt"] - before["prompt"]) * pi
                + (tally["completion"] - before["completion"]) * po
            ) / 1e6
            for k in samples:
                samples[k].extend(r[k])
            scores.append(r["rating_score"])
        cost = (tally["prompt"] * pi + tally["completion"] * po) / 1e6
        lat = sorted(rec["latency"])
        kinds = defaultdict(int)
        for f in rec["failures"]:
            kinds[f["kind"]] += 1
        gate_pass = sum(1 for g in rec["gate"] if g["pass"])
        entry.update(
            status="stopped_budget" if stopped else "ok",
            tokens_in=tally["prompt"],
            tokens_out=tally["completion"],
            usd_cost=round(cost, 4),
            usd_cost_note=(
                "uncached, from the price above (unverified)"
                if f"{provider}/{model}" in prices
                else "unpriced: cost at the app fallback rate"
            ),
            latency_s={
                "calls": len(lat),
                "median": round(statistics.median(lat), 1) if lat else None,
                "max": round(lat[-1], 1) if lat else None,
            },
            pack_seconds_mean=(
                round(statistics.mean(rec["pack_seconds"]), 1)
                if rec["pack_seconds"]
                else None
            ),
            gate={
                "pass": gate_pass,
                "raw_pass": sum(1 for g in rec["gate"] if g["raw_pass"]),
                "total": len(rec["gate"]),
                "detail": rec["gate"],
            },
            failures_by_kind=dict(kinds),
            failures=rec["failures"][:25],
            rating_scores=scores,
            operations={k: _total(v) for k, v in samples.items() if v},
        )
        report["models"][key] = entry
        print(
            f"{key}: gate {gate_pass}/{len(rec['gate'])} failures {dict(kinds)} ${cost:.4f}",
            flush=True,
        )
    report["spent_usd"] = round(spent, 4)
    out = Path(__file__).resolve().parents[2] / "eval_results"
    out.mkdir(exist_ok=True)
    path = out / f"{a.out}_{report['date']}.json"
    path.write_text(json.dumps(report, indent=2))
    print("wrote", path, f"spent ${spent:.4f}")


if __name__ == "__main__":
    asyncio.run(main())
