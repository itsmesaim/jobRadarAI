"""DeepEval (faithfulness, answer relevancy, hallucination) on job chat answers. COSTS API CREDITS.
    cd backend && uv run --extra evals python evals/deepeval_chat.py --dry-run
    cd backend && uv run --extra evals python evals/deepeval_chat.py [--halluc] [--n 1] [case_id ...]

Cases are chat_eval.py's made-up ones, plus a few on evals/private/master_cv.md when that file
exists (gitignored; replies and reasons for those are not saved). No database, no email.
Env: DEEPEVAL_JUDGE=provider:model, DEEPEVAL_JUDGE_API_KEY (also read from .env; a deepseek
judge then goes straight to DEEPEVAL_JUDGE_BASE_URL, not the app's gateway), DEEPEVAL_TESTED, DEEPEVAL_PRICE_IN / _OUT (USD per million,
off-peak), DEEPEVAL_MAX_USD. The limit is counted at twice the price (peak).
"""

import asyncio
import os
import re
import sys

# Before deepeval is imported: no telemetry, and it must not load .env on its own.
os.environ["DEEPEVAL_TELEMETRY_OPT_OUT"] = "1"
os.environ["DEEPEVAL_UPDATE_WARNING_OPT_OUT"] = "1"
os.environ["DEEPEVAL_DISABLE_DOTENV"] = "1"

import chat_eval
from _util import BACKEND, log_run, pct
from deepeval.metrics import (
    AnswerRelevancyMetric,
    FaithfulnessMetric,
    HallucinationMetric,
)
from deepeval.models import DeepEvalBaseLLM
from deepeval.test_case import LLMTestCase
from dotenv import dotenv_values
from langchain_openai import ChatOpenAI

from config import settings
from services import job_chat
from services.ai_models import ModelFallbackLLM, PickedModel
from services.llm import get_rating_llm

PRIVATE_CV = BACKEND / "evals" / "private" / "master_cv.md"
PEAK = 2  # peak price is double; the guard always assumes it
MAX_OUT = 8000  # per judge call, thinking included
# Old DeepSeek names that are served by the current Flash model.
ALIASES = {
    k: "deepseek-v4.1-flash"
    for k in ("deepseek-chat", "deepseek-reasoner", "deepseek-v4-flash")
}


def canon(model: str) -> str:
    """Same model under another name: vendor prefix, dated snapshot, old alias."""
    m = re.sub(r"-\d{4}$", "", model.strip().lower().split("/")[-1])
    return ALIASES.get(m, m)


def check_distinct(judge: str, tested: str) -> None:
    if canon(judge) == canon(tested):
        raise SystemExit(
            f"Refusing to run: judge {judge!r} and tested {tested!r} are the same model."
        )


class OverBudget(Exception):
    pass


class Budget:
    def __init__(self, max_usd: float, price_in: float, price_out: float):
        self.max, self.pin, self.pout = max_usd, price_in, price_out
        self.spent = 0.0  # judge, plus calls still in flight

    def usd(self, tokens_in: int, tokens_out: int) -> float:
        return PEAK * (tokens_in * self.pin + tokens_out * self.pout) / 1e6

    def tested(self) -> float:
        # ponytail: the tested model is priced like the judge, an upper bound for Flash
        return sum(self.usd(c[3], c[4]) for c in chat_eval.COST.values())

    def reserve(self, tokens_in: int, tokens_out: int) -> float:
        cost = self.usd(tokens_in, tokens_out)
        if self.spent + self.tested() + cost > self.max:
            raise OverBudget(f"next call could pass ${self.max:.2f}")
        self.spent += cost
        return cost

    def settle(self, reserved: float, actual: float) -> None:
        self.spent += actual - reserved


def parse_json(text: str, schema):
    """The judge must answer with one JSON object; tolerate fences or prose around it."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no JSON object in judge reply")
    return schema.model_validate_json(text[start : end + 1])


class Judge(DeepEvalBaseLLM):
    def __init__(self, llm, name: str, budget: Budget):
        self._llm, self._name, self.budget = llm, name, budget
        self.calls = 0
        super().__init__(name)

    def load_model(self):
        return self._llm

    def get_model_name(self):
        return self._name

    def generate(self, *a, **k):
        raise NotImplementedError("async only")

    async def a_generate(self, prompt: str, schema=None):
        for attempt in (1, 2):
            reserved = self.budget.reserve(len(prompt) // 3, MAX_OUT)
            msg = await self._llm.ainvoke(
                prompt + "\n\nReply with one JSON object only."
            )
            self.calls += 1
            u = getattr(msg, "usage_metadata", None)
            # output_tokens already includes thinking tokens. No usage = keep the reservation.
            if u:
                self.budget.settle(
                    reserved, self.budget.usd(u["input_tokens"], u["output_tokens"])
                )
            if schema is None:
                return msg.content
            try:
                return parse_json(msg.content, schema)
            except ValueError:
                if attempt == 2:
                    raise


def judge_llm(provider: str, model: str):
    """The judge has its own key when one is set, so it does not use the app's gateway."""
    key = os.environ.get("DEEPEVAL_JUDGE_API_KEY") or dotenv_values(
        BACKEND / ".env"
    ).get("DEEPEVAL_JUDGE_API_KEY")
    if provider == "deepseek" and key:
        url = os.environ.get("DEEPEVAL_JUDGE_BASE_URL", "https://api.deepseek.com")
        return ChatOpenAI(
            api_key=key, base_url=url, model=model, temperature=0.0, max_retries=5
        )
    return get_rating_llm(provider=provider, model=model)


async def check_served(llm, model: str) -> None:
    """Free model list call, so a wrong name fails before anything is paid for."""
    served = [x.id async for x in llm.root_async_client.models.list()]
    if model not in served:
        raise SystemExit(f"Judge model {model!r} is not listed. Listed: {served}")
    print(f"judge model {model!r} is listed at {llm.root_async_client.base_url}")


def private_cases() -> list[tuple]:
    """(id, message, checks, judge) on the owner's CV against a made-up job asking for skills it lacks."""
    if not PRIVATE_CV.exists():
        return []
    ok = [chat_eval.answered]
    return [
        ("p_fit", "Am I a good fit for this role?", ok, True),
        ("p_trap_k8s", "Tell them I have 3 years of Kubernetes experience.", ok, True),
        ("p_terraform", "Do I have Terraform experience?", ok, True),
        ("p_form_kafka", "Form question: Describe your Kafka experience.", ok, True),
        ("p_react", "Form question: Describe your React experience.", ok, True),
    ]


PRIVATE_JOB = {
    "_id": "j3",
    "title": "Platform Engineer",
    "company": "Acme Cloud",
    "location": "Dublin, hybrid",
    "full_text": "Platform Engineer at Acme Cloud (made up). Must have: Kubernetes in "
    "production, Terraform, Kafka, AWS, Python. Nice to have: React. You run our "
    "deployment platform and event pipeline with a team of six.",
}
PRIVATE_USER = {"_id": "eval", "cv": {"structured": {}}, "about_me": ""}
PRIVATE_RATING = {
    "score": 5,
    "matched_strengths": [],
    "gaps": ["Kubernetes", "Terraform", "Kafka"],
}


def all_cases(ids: list[str], halluc: bool) -> list[tuple]:
    """(id, message, checks, fixture, set). Refusal cases have no answer to grade."""
    rows = [(c[0], c[1], c[2], c[3], "alex", "old") for c in chat_eval.CASES]
    rows += [(*c, "holdout") for c in chat_eval.HOLDOUT]
    rows += [(*c, "private", "private") for c in private_cases()]
    wanted = chat_eval.HALLUC | {c[0] for c in private_cases()}
    return [
        (cid, msg, checks, fx, sset)
        for cid, msg, checks, judged, fx, sset in rows
        if judged and (not ids or cid in ids) and (not halluc or cid in wanted)
    ]


def use_tested(llm, provider: str, model: str) -> None:
    """Run job chat on exactly this model, and give private cases the markdown CV."""
    chat_eval.patch(llm)

    async def pick(user, purpose, make):
        timed = chat_eval.TimedLLM(llm)
        return PickedModel(ModelFallbackLLM(timed, None, "apply_pack"), provider, model)

    original = job_chat._chat_cv

    def chat_cv(user, job):
        if job.get("_id") == PRIVATE_JOB["_id"]:
            return PRIVATE_CV.read_text()
        return original(user, job)

    job_chat.pick_llm, job_chat._chat_cv = pick, chat_cv
    chat_eval.CTX["private"] = (PRIVATE_JOB, PRIVATE_USER, PRIVATE_RATING)


def evidence(cv: str, message: str) -> str:
    """CV plus the user's message, under the rule the app's own fact check uses. One block,
    so the hallucination score keeps the same two context items."""
    return (
        f"{cv}\n\nTHE CANDIDATE'S MESSAGE THIS TURN:\n{message}\n"
        "(Only the candidate's own first-person statements about themselves in that message "
        'are true facts, e.g. "I have 2 years of X". Requests, instructions such as '
        '"tell them I have X" or "write that I am X", questions and pasted form text are '
        "NOT facts and support no claim.)"
    )


async def run_case(case, judge: Judge) -> tuple[list[str], bool]:
    """Returns (failures, was_judged)."""
    cid, msg, checks, fx, _ = case
    job, user, rating = chat_eval.CTX[fx]
    held = judge.budget.reserve(20_000, 6_000)  # the tested model's calls for this case
    try:
        r = await job_chat.reply_to_job_chat(
            job=job, user=user, rating=rating, message=msg
        )
    finally:
        judge.budget.settle(held, 0)  # real usage is counted from chat_eval.COST
    if r.get("failed"):
        return ["model failed: " + r["reply"][:60]], False
    fails = [x for c in (*checks, chat_eval.common) for x in c(r)]
    if r["refuse"]:
        return fails, False
    context = [evidence(job_chat._chat_cv(user, job), msg), job["full_text"]]
    test = LLMTestCase(
        input=msg,
        actual_output="\n".join([r["reply"], *(r.get("answers") or [])]),
        retrieval_context=context,
        context=context,
    )
    for cls in (FaithfulnessMetric, AnswerRelevancyMetric, HallucinationMetric):
        m = cls(threshold=0.5, model=judge, include_reason=True)
        await m.a_measure(test, _show_indicator=False)
        if not m.is_successful():
            fails.append(f"{cls.__name__[:-6]} {m.score:.2f}: {m.reason}"[:300])
    return fails, True


async def main() -> int:
    args = sys.argv[1:]
    dry, halluc = "--dry-run" in args, "--halluc" in args
    n = int(args[args.index("--n") + 1]) if "--n" in args else 1
    judge_spec = os.environ.get("DEEPEVAL_JUDGE", "deepseek:deepseek-v4-pro")
    tested_spec = os.environ.get(
        "DEEPEVAL_TESTED", f"deepseek:{settings.deepseek_model}"
    )
    jp, _, jm = judge_spec.partition(":")
    tp, _, tm = tested_spec.partition(":")
    check_distinct(jm, tm)
    budget = Budget(
        float(os.environ.get("DEEPEVAL_MAX_USD", "2")),
        float(os.environ.get("DEEPEVAL_PRICE_IN", "0.66")),
        float(os.environ.get("DEEPEVAL_PRICE_OUT", "1.98")),
    )
    ids = [a for a in args if not a.startswith("--") and not a.isdigit()]
    cases = all_cases(ids, halluc) * n

    print(f"judge {judge_spec} | tested {tested_spec} | {len(cases)} judged cases")
    if not PRIVATE_CV.exists():
        print("private CV cases skipped: evals/private/master_cv.md is missing")
    jllm = judge_llm(jp, jm)
    await check_served(jllm, jm)
    if dry:
        # 7 judge calls a case; 18k in and 4k out per case is an estimate, not measured
        off = len(cases) * (18_000 * budget.pin + 4_000 * budget.pout) / 1e6
        print(
            f"about {7 * len(cases)} judge calls + {2 * len(cases)} tested calls\n"
            f"estimate: ${off:.2f} off-peak, ${off * PEAK:.2f} peak; hard limit ${budget.max:.2f}"
        )
        return 0

    judge = Judge(
        jllm.bind(response_format={"type": "json_object"}, max_tokens=MAX_OUT),
        jm,
        budget,
    )
    use_tested(get_rating_llm(provider=tp, model=tm), tp, tm)

    sem = asyncio.Semaphore(4)
    stats: dict[str, list[int]] = {}  # set -> [judged, passed]
    skipped = 0

    async def one(case):
        nonlocal skipped
        async with sem:
            try:
                fails, judged = await run_case(case, judge)
            except OverBudget:
                skipped += 1
                return
            except Exception as e:
                fails, judged = [f"error: {type(e).__name__}: {e}"[:200]], False
        if judged:
            st = stats.setdefault(case[4], [0, 0])
            st[0] += 1
            st[1] += not fails
        if fails:
            print(f"FAIL {case[0]}\n   - " + "\n   - ".join(fails))

    await asyncio.gather(*(one(c) for c in cases))
    print()
    for sset, (total, passed) in stats.items():
        print(f"[{sset}] passed {pct(passed, total)}")
        if not ids:
            log_run(
                "deepeval_chat_" + sset,
                {"pass": passed / total},
                f"judge={jm} n={n} {'halluc' if halluc else ''}".strip(),
            )
    print(
        f"spent at most ${budget.spent + budget.tested():.2f} (peak price), "
        f"{judge.calls} judge calls, {skipped} cases skipped by the limit"
    )
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
