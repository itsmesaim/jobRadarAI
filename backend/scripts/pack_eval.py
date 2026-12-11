"""Score REAL model output against the regression cases. Costs API credits.

    cd backend && uv run python scripts/pack_eval.py [case_name ...]

Each case asks the configured model for a pack (master CV from the fixture,
fixed job text), then runs services.pack_quality.check_pack on the result.
Run it before and after a prompt or model change and compare the failure lists.
Uses the default model from .env; no database, no user account touched.
"""

import asyncio
import sys

sys.path.insert(0, ".")

import services.apply_pack as ap
from services.ai_models import ModelFallbackLLM, PickedModel
from services.llm import get_rating_llm
from services.pack_quality import check_pack
from tests.fixtures.pack_cases import CASES

JOBS = {
    "backend": "Backend Engineer, Acme Billing. We run FastAPI and PostgreSQL, deploy with Docker and Kubernetes. "
    "You will own invoicing services, write tests, and work with support on billing errors. "
    * 3,
    "junior": "Junior Frontend Developer, Brightside. React, JavaScript, HTML, CSS and TypeScript. "
    "You will build interface features with a small team and learn on the job. " * 3,
}


async def run(case: dict) -> None:
    llm = get_rating_llm()

    async def pick(user, purpose, make):
        return PickedModel(ModelFallbackLLM(llm, None, "apply_pack"), "env", "env")

    async def brief(*a, **k):
        return ""

    ap.pick_llm, ap.generate_job_brief = pick, brief
    user = {"_id": "eval", "cv": {"structured": {**case["structured"], "name": "Eval"}}}
    job = {
        "_id": "j",
        "title": case["name"],
        "company": "Eval",
        "full_text": JOBS[case["name"]],
    }
    done = None
    async for kind, data in ap.generate_apply_pack_stream(
        job, user, {"score": 8, "matched_strengths": []}
    ):
        if kind == "done":
            done = data
    content = ap.ApplyPackContent(**done["content"])
    fails = check_pack(
        content,
        master_text=case["master"],
        structured=case["structured"],
        jd_text=job["full_text"],
        company=job["company"],
        title=job["title"],
    )
    cov = done["ats"]["coverage"]
    print(
        f"{case['name']}: coverage {cov['combined_pct']}% (draft {cov.get('draft_pct')}%), "
        f"{'PASS' if not fails else 'FAIL'}"
    )
    for f in fails:
        print("   -", f)


async def main() -> None:
    wanted = set(sys.argv[1:])
    for make in CASES:
        case = make()
        if not wanted or case["name"] in wanted:
            await run(case)


asyncio.run(main())
