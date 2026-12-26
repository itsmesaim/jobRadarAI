"""Chat router eval (free, no model). cd backend && uv run python evals/router_eval.py

route_free_reply decides which messages skip the chat model. The expensive error is a FALSE route:
a real job question hijacked by a canned reply, an FAQ, a pack-build prompt or an add-to-CV proposal.
The cheap error is a missed route (goes to the model, costs a credit).
Labels: llm | canned (greeting, thanks, pointers, feedback) | faq | build_pack | add_cv
"""

import sys

from _util import log_run, pct
from services import faq_rag, job_chat

if "--keyword" in sys.argv:
    faq_rag._index_failed = True

CASES = [
    # job questions that MUST reach the model
    *[
        (m, "llm")
        for m in [
            "is this job a good fit for me",
            "what is the salary range",
            "does this role offer remote work",
            "how do i cover my lack of kubernetes experience",
            "give me 5 interview questions for this role",
            "write a follow up email to the recruiter",
            "what should i say about my gap year",
            "is this job a scam?",
            "is the salary negotiable",
            "what does this company do",
            "should i apply to this one",
            "summarise the job description",
            "what are my weak points for this job",
            "answer this form question: why do you want to work here?",
            "compare this with the Stripe job i saw",
            "I know the hiring manager, how do i mention that",
            "my friend works there, can i use that in my letter",
            "i know they use Python, is that a plus for me",
            "what does the company privacy policy say about candidates",
            "the senior title worries me, is it too junior for me",
            "how do credits work at this company",
            "tell me about the indeed listing for this company",
            "what is their tech stack",
            "is there a visa for this job",
            "do they offer a model for equity",
            "what would a track record look like for this role",
            "the job description is bad, what does it actually want",
            "this role looks broken, what is the real scope",
            "i want to complain to the recruiter about the slow process, help me word it",
            "make it shorter",
            "make it more formal",
            "rewrite my last answer",
            "tell me a joke",
            "what is the weather today",
            "write python code to sort a list",
        ]
    ],
    # canned / local
    *[
        (m, "canned")
        for m in [
            "hi",
            "hello",
            "good morning",
            "thanks",
            "thank you!",
            "this app is broken",
            "the site is slow and confusing",
            "i want to report a bug",
            "contact support",
            "i want to complain",
            "delete my account",
            "i need more credits",
            "i ran out of credits",
            "the score is wrong",
            "this job is closed",
            "this posting looks like a scam.",
        ]
    ],
    # build pack
    *[
        (m, "build_pack")
        for m in [
            "make my cv and cover letter",
            "build a tailored cv",
            "generate an apply pack",
            "write a cover letter for this job",
            "create a resume for this role",
            "give me a cv for this one",
        ]
    ],
    # add to cv
    *[
        (m, "add_cv")
        for m in [
            "add Terraform as a skill",
            "i also know Docker",
            "add this to my cv",
            "i also worked as a QA engineer at Acme",
            "i'm skilled in Kubernetes",
        ]
    ],
    # product questions
    *[
        (m, "faq")
        for m in [
            "who built this app",
            "what is the master cv",
            "which model do you use",
            "how do i use this app",
            "what is kanban in this app",
            "what is the token limit",
        ]
    ],
]


# HOLDOUT: written before any router fix and never tuned against. Different wording, same intents.
HOLDOUT = [
    *[
        (m, "llm")
        for m in [
            "i know they use Python, but do they use FastAPI?",
            "i know the recruiter, should i message them directly",
            "as far as i know the role is hybrid, is that right",
            "i know i am underqualified, how should i frame it",
            "i know nothing about their product, what should i read before the interview",
            "i also have a job offer elsewhere, how do i compare the two",
            "i have a project deadline next week, how do i fit the interview in",
            "i also have questions about the benefits package",
            "do you know if they offer relocation",
            "i know python well, is this a good fit for me",
            "i know the team lead from a meetup, can i mention it",
            "can you help me write a thank you note after the interview",
            "what is the dress code",
            "how long should my cover letter be",
            "write me a poem about my job search",
            "what is the interview process like",
            "is 3 years enough for the 5 years requirement",
            "do i need a degree for this",
            "how should i answer tell me about yourself",
            "glassdoor reviews for this company are bad, should i still apply",
            "i also work as a freelancer at weekends, should i mention it",
            "what is 12 times 12",
        ]
    ],
    *[
        (m, "add_cv")
        for m in [
            "add Rust to my skills",
            "i know Go and Rust",
            "put this on my cv",
            "i also have a project called Weatherly",
            "i also worked as a data analyst at Initech",
            "add GraphQL as a skill",
            "i'm skilled in Figma",
            "add my role Support Engineer at Globex",
        ]
    ],
    *[
        (m, "canned")
        for m in [
            "hey there",
            "thanks a lot",
            "good evening",
            "the site is really slow",
            "i have a complaint about the app",
            "remove my account",
        ]
    ],
    *[
        (m, "build_pack")
        for m in [
            "create my cover letter",
            "can you generate my tailored cv",
            "build me an apply pack for this job",
        ]
    ],
    *[
        (m, "faq")
        for m in [
            "what does track do in this app",
            "who made this site",
            "what is an apply pack in jobradar",
        ]
    ],
]


def label(r: dict | None) -> str:
    if not r:
        return "llm"
    if r.get("action") == "confirm_pack":
        return "build_pack"
    if r.get("action") == "propose_master_cv":
        return "add_cv"
    return "faq" if r.get("source") == "faq_rag" else "canned"


def run(name: str, cases: list) -> None:
    ok = hijack = missed = wrong = 0
    bad = []
    n_llm = sum(1 for _, e in cases if e == "llm")
    for msg, exp in cases:
        got = label(job_chat.route_free_reply(msg, has_prior_reply=True))
        if got == exp:
            ok += 1
            continue
        if exp == "llm":
            hijack += 1
        elif got == "llm":
            missed += 1
        else:
            wrong += 1
        bad.append((msg, exp, got))
    n = len(cases)
    print(
        f"== {name} ({n} cases, faq mode {'vector' if faq_rag._get_vector_index() else 'keyword'})"
    )
    print(
        f"correct {pct(ok, n)}\nHIJACKED job question (should reach model) {pct(hijack, n_llm)}"
    )
    print(
        f"missed route (costs a credit) {pct(missed, n - n_llm)}\nwrong route {pct(wrong, n - n_llm)}"
    )
    for m, e, g in bad:
        print(f"  FAIL {m!r}: expected {e}, got {g}")
    log_run(
        "router" if name == "main" else "router_" + name,
        {"correct": ok / n, "hijack": hijack / n_llm, "missed": missed / (n - n_llm)},
    )


def main() -> None:
    run("main", CASES)
    run("holdout", HOLDOUT)


if __name__ == "__main__":
    main()
