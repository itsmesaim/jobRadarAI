"""JD chunk retrieval eval (embeddings only, a few cents). cd backend && uv run python evals/jd_retrieval_eval.py

rating._retrieve_relevant_jd_context keeps the JD chunks closest to the CV when the posting is longer
than the char budget. Needle test: bury the lines a rater must see (must-have skills, salary, visa,
location) deep in a long boilerplate posting, then check they survive the budget.
Compared against the old head truncation. Query = a CV, like the rating call does.
"""

import asyncio
import random

from _util import log_run, pct
from services import rating
from services.llm import get_embeddings

BOILER = [
    "About us: we are a fast growing company with a friendly culture and flexible working. We value diversity, "
    "inclusion and belonging and are an equal opportunity employer. Our teams celebrate wins together.",
    "Benefits: private health cover, 25 days holiday, pension matching, learning budget, gym membership, "
    "free lunches on office days, team offsites, birthday leave and a bike to work scheme.",
    "Our values: customer obsession, ownership, bias for action, continuous learning, respect and kindness. "
    "We believe great products come from great teams and honest feedback.",
    "How we hire: an intro call, a take home task, a technical conversation and a final chat with the team. "
    "We aim to reply within a week. Let us know if you need any adjustments for interviews.",
    "Company history: founded in 2012 we have grown from a small office to several locations. We were named "
    "a great place to work three years running and raised our latest funding round last year.",
]
# (needle sentence, CV text that should pull it in)
NEEDLES = [
    (
        "You must have 3 years of production Terraform and AWS networking experience (VPC, Transit Gateway).",
        "Platform engineer. Terraform modules for AWS VPC and Transit Gateway, Kubernetes, Python.",
    ),
    (
        "The salary range for this role is 85,000 to 95,000 EUR plus bonus.",
        "Senior backend engineer expecting a competitive salary in Ireland. Python, PostgreSQL.",
    ),
    (
        "We cannot offer visa sponsorship. Candidates must already hold the right to work in Ireland.",
        "Software engineer on a Stamp 1G visa in Dublin looking for sponsorship. Java, Spring.",
    ),
    (
        "This is a hybrid role: three days a week in our Cork office is required.",
        "Remote-first frontend developer living in Galway. React, TypeScript, GraphQL.",
    ),
    (
        "Requirements: strong experience with Apache Kafka, Flink and streaming data pipelines at scale.",
        "Data engineer. Built Kafka and Flink streaming pipelines processing 5 billion events a day.",
    ),
    (
        "The role involves on-call rotation every fourth week and incident response ownership.",
        "SRE with PagerDuty on-call, incident commander and postmortem experience. Go, Prometheus.",
    ),
]
BUDGET = 4000


def make_jd(rng: random.Random, needle: str, pos: float) -> str:
    paras = [rng.choice(BOILER) + f" (ref {rng.randint(100, 999)})" for _ in range(40)]
    paras[int(pos * (len(paras) - 1))] = needle
    return "\n\n".join(paras)


async def main() -> None:
    emb = get_embeddings()
    rng = random.Random(7)
    hit_rag = hit_head = n = 0
    miss = []
    for needle, cv in NEEDLES:
        for pos in (0.1, 0.5, 0.9):
            jd = make_jd(rng, needle, pos)
            chunks = rating.chunk_text(
                jd, chunk_size=rating.JD_CHUNK_SIZE, overlap=rating.JD_CHUNK_OVERLAP
            )
            vecs = await emb.aembed_documents(chunks)
            job = {
                "full_text": jd,
                "jd_chunks": [
                    {"text": t, "embedding": v} for t, v in zip(chunks, vecs)
                ],
            }
            out = await rating._retrieve_relevant_jd_context(
                job, cv, char_budget=BUDGET
            )
            key = needle[:40]
            n += 1
            hit_rag += key in out
            hit_head += key in jd[:BUDGET]
            if key not in out:
                miss.append((needle[:50], pos))
    print(
        f"JD {len(jd)} chars, budget {BUDGET}\nneedle kept by RAG retrieval: {pct(hit_rag, n)}\nneedle kept by head truncation (old): {pct(hit_head, n)}"
    )
    for m in miss:
        print("  MISS", m)
    log_run("jd_retrieval", {"rag": hit_rag / n, "head": hit_head / n})


if __name__ == "__main__":
    asyncio.run(main())
