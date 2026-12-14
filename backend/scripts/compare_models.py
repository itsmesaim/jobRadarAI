"""Run one CV + job through the apply pack on a chosen provider and model, and save
the output, the rejected claims, tokens, time and cost.

    uv run python scripts/compare_models.py --provider nodion --runs 3
    DEEPSEEK_OFFICIAL_API_KEY=... uv run python scripts/compare_models.py --provider deepseek-official

Without --folder it uses the made-up person in tests/fixtures. With --folder it reads
cv.json (structured CV), cv.pdf or cv.txt, and job.txt from there and writes to
<folder>/out; only git-ignored folders are accepted. Uses a throwaway database on
localhost (start a mongod first) and never the one in .env. Tracing is off.
"""

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
PROVIDERS = {
    # base url, default model, price per 1M in, out, currency
    "nodion": (
        "https://api.nodion.ai/v1",
        "deepseek/deepseek-v4.1-flash",
        0.15,
        0.60,
        "EUR",
    ),
    "deepseek-official": (
        "https://api.deepseek.com",
        "deepseek-flash",
        0.15,
        0.60,
        "USD",
    ),
}


def args_from_cli():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--provider", choices=PROVIDERS, required=True)
    p.add_argument("--model")
    p.add_argument("--runs", type=int, default=1)
    p.add_argument(
        "--folder", type=Path, help="git-ignored folder with a CV and job.txt"
    )
    p.add_argument("--price-in", type=float)
    p.add_argument("--price-out", type=float)
    p.add_argument(
        "--case", default="alex_sample", help="fixture name in tests/fixtures"
    )
    p.add_argument("--mongo", default="mongodb://localhost:27017")
    return p.parse_args()


def set_environment(a) -> str | None:
    """Before the app is imported. Returns a reason to skip, or None."""
    base, model, *_ = PROVIDERS[a.provider]
    a.model = a.model or model
    os.environ.update(
        MONGO_URI=a.mongo,
        MONGO_USER="",
        MONGO_DB="model_compare_scratch",
        LANGSMITH_TRACING="false",
        LANGCHAIN_TRACING_V2="false",
        DEEPSEEK_BASE_URL=base,
        DEEPSEEK_MODEL=a.model,
        LLM_PROVIDER="deepseek",
        RATING_PROVIDER="deepseek",
        RATING_MODEL=a.model,
        APPLY_PACK_PROVIDER="deepseek",
        APPLY_PACK_MODEL=a.model,
    )
    if a.provider == "deepseek-official":
        key = os.environ.get("DEEPSEEK_OFFICIAL_API_KEY", "").strip()
        if not key:
            return "DEEPSEEK_OFFICIAL_API_KEY is not set"
        os.environ["DEEPSEEK_API_KEY"] = key
    return None


async def load_case(folder: Path | None, case: str) -> dict:
    if not folder:
        return json.loads((BACKEND / f"tests/fixtures/{case}.json").read_text())
    if subprocess.run(
        ["git", "-C", BACKEND, "check-ignore", "-q", folder.resolve()]
    ).returncode:
        sys.exit(
            f"{folder} is not git-ignored; real CVs must not reach the repository."
        )
    if (folder / "cv.json").exists():
        cv = json.loads((folder / "cv.json").read_text())
    else:
        from services.cv_parser import extract_text, parse_cv_with_llm

        source = next(folder.glob("cv.*"))
        cv = await parse_cv_with_llm(extract_text(source.read_bytes(), source.suffix))
    text = (folder / "job.txt").read_text()
    title = text.strip().split("\n")[0][:80]
    return {
        "cv": cv,
        "about_me": "",
        "job": {"title": title, "company": "", "location": "", "full_text": text},
        "rating": {"score": 8, "matched_strengths": [], "gaps": []},
    }


def bullet_counts(cv: dict, content: dict, rejected: list) -> dict:
    """How many shipped bullets are word for word the input's own."""

    def norm(text):
        return text.strip().rstrip(".").lower()

    source = {
        norm(b)
        for e in (cv.get("experience") or []) + (cv.get("projects") or [])
        for b in e.get("bullets") or []
    }
    shipped = [b["text"] for r in content["tailored_experience"] for b in r["bullets"]]
    shipped += [b for p in content["selected_projects"] for b in p["bullets"]]
    return {
        "bullets": len(shipped),
        "bullets_untouched": sum(norm(b) in source for b in shipped),
        "bullets_fallback": sum(r["outcome"] == "original text" for r in rejected),
    }


async def main(a):
    from bson import ObjectId

    import services.apply_pack as ap
    from database import connect_to_mongo, get_database
    from services.apply_pack import ApplyPackContent
    from services.cv_latex_boilerplate import (
        compile_apply_pack_cover_letter_pdf,
        compile_apply_pack_cv_pdf,
    )

    await connect_to_mongo()
    db = get_database()
    case = await load_case(a.folder, a.case)
    out = a.folder / "out" if a.folder else BACKEND / "eval_results/runs/grounding"
    out = out / f"{datetime.now():%Y%m%d-%H%M%S}-{a.case}-{a.provider}"
    out.mkdir(parents=True)
    _, _, price_in, price_out, currency = PROVIDERS[a.provider]
    price_in = a.price_in if a.price_in is not None else price_in
    price_out = a.price_out if a.price_out is not None else price_out

    steps: list[dict] = []
    real_run = ap._run_structured
    before_check: dict = {}
    real_ground = ap.claim_check.ground

    async def kept_ground(content, **kw):
        before_check.clear()
        before_check.update(content.model_dump())
        return await real_ground(content, **kw)

    ap.claim_check.ground = kept_ground

    class Counted:  # the raw reply carries the token counts of this one step
        def __init__(self, llm, used):
            self.llm, self.used = llm, used

        async def ainvoke(self, messages):
            out = await self.llm.ainvoke(messages)
            usage = getattr(out.get("raw"), "usage_metadata", None) or {}
            self.used["tokens_in"] = usage.get("input_tokens", 0)
            self.used["tokens_out"] = usage.get("output_tokens", 0)
            return out

    async def timed(llm, messages, *, step, **kw):
        started, used = time.monotonic(), {"step": step}
        try:
            return await real_run(Counted(llm, used), messages, step=step, **kw)
        finally:
            used["seconds"] = round(time.monotonic() - started, 1)
            steps.append(used)

    ap._run_structured = timed
    await db.jd_keywords.delete_many(
        {}
    )  # run 1 pays for extraction, later runs reuse it

    async def spend() -> tuple[int, int, int]:
        total = [0, 0, 0]
        async for d in db.ai_spend.find():
            total[0] += d.get("calls", 0)
            total[1] += d.get("prompt_tokens", 0)
            total[2] += d.get("completion_tokens", 0)
        return tuple(total)

    rows = []
    for n in range(1, a.runs + 1):
        user = {
            "_id": ObjectId(),
            "name": case["cv"].get("name"),
            "cv": {"structured": case["cv"], "raw_text": json.dumps(case["cv"])},
            "about_me": case.get("about_me", ""),
            "showcase_projects": case.get("showcase_projects", []),
        }
        await db.users.insert_one(user)
        job = {"_id": ObjectId(), **case["job"]}
        steps.clear()
        before, started, done = await spend(), time.monotonic(), None
        async for kind, payload in ap.generate_apply_pack_stream(
            job, user, case["rating"]
        ):
            if kind == "done":
                done = payload
        seconds = round(time.monotonic() - started, 1)
        calls, tokens_in, tokens_out = (x - y for x, y in zip(await spend(), before))
        ats, content = done["ats"], done["content"]
        check = ats["claim_check"]

        def price(i, o):
            return (i * price_in + o * price_out) / 1e6

        cost = price(tokens_in, tokens_out)
        new = ("keywords", "attribute", "verify", "regenerate", "reverify")
        extra = [s for s in steps if s["step"] in new]
        extra_cost = price(
            sum(s.get("tokens_in", 0) for s in extra),
            sum(s.get("tokens_out", 0) for s in extra),
        )
        skills = lambda c: [i for g in c["selected_skills"] for i in g["items"]]
        row = {
            "run": n,
            "keywords": len(ats["matched"]) + len(ats["missing"]),
            "score": ats["alignment_pct"],
            "calls": calls,
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "seconds": seconds,
            "cost": f"{cost:.4f} {currency}",
            "claims": check["checked"],
            "rejected": len(check["rejected"]),
            "check_mode": check["mode"],
            "check_calls": check["model_calls"],
            "check_seconds": check["seconds"],
            "extra_calls": len(extra),
            "extra_cost": f"{extra_cost:.4f} {currency}",
            "letter_words": check["letter"]["words"],
            "letter_rewritten": check["letter"]["rewritten"],
            "letter_needs_edits": check["letter"]["needs_edits"],
            **bullet_counts(case["cv"], content, check["rejected"]),
            "skills_before": len(skills(before_check)),
            "skills_after": len(skills(content)),
        }
        rows.append(row)
        folder = out / f"run{n}"
        folder.mkdir()
        (folder / "result.json").write_text(
            json.dumps(
                {
                    "model": a.model,
                    "row": row,
                    "steps": steps,
                    "rejected": check["rejected"],
                    "before": before_check,
                    "after": content,
                },
                indent=2,
                default=str,
            )
        )
        for label, data in (("before", before_check), ("after", content)):
            parsed = ApplyPackContent(**data)
            (folder / f"cv-{label}.pdf").write_bytes(
                compile_apply_pack_cv_pdf(user, job, parsed)[0]
            )
            (folder / f"letter-{label}.pdf").write_bytes(
                compile_apply_pack_cover_letter_pdf(user, job, parsed)
            )
        print("ROW " + json.dumps(row))
    print(f"SAVED {out}")


if __name__ == "__main__":
    a = args_from_cli()
    if reason := set_environment(a):
        print(f"SKIPPED {a.provider}: {reason}")
        sys.exit(0)
    sys.path.insert(0, str(BACKEND))
    os.chdir(BACKEND)
    asyncio.run(main(a))
