"""FAQ RAG eval (free: embeddings only, no chat model).  cd backend && uv run python evals/faq_eval.py [--keyword]

Per query it checks the three things that can go wrong:
  wrong answer   answered with a different FAQ (the worst one, user gets a confident wrong answer)
  false answer   answered an out-of-scope question that should reach the chat model
  miss           in-scope question left unanswered (safe: the chat model still answers, but costs credits)
Also sweeps VECTOR_MAX_DIST so the cutoff can be picked from data, not guessed.
--keyword forces the offline fallback (no embeddings).
"""

import sys

from _util import log_run, pct
from services import faq_rag

IN = {
    "who-built": [
        "who built this app",
        "who is the founder",
        "who made jobradar?",
        "is there a team behind this",
        "who created this website",
        "whose product is this",
        "tell me about the developer",
    ],
    "why-built": [
        "why does this exist",
        "what is the purpose of this tool",
        "why was jobradar made",
        "what problem does this solve",
        "what is the idea behind this app",
    ],
    "what-is": [
        "what is this app",
        "explain what it does",
        "what is jobradar",
        "give me an overview of the product",
        "what does this website do",
    ],
    "how-to-use": [
        "how do i get started",
        "is there a tutorial",
        "how does this work",
        "how do i use the app",
        "i am new here, where do i begin",
    ],
    "job-chat": [
        "what can I ask in the job chat",
        "chat rules",
        "what questions are allowed here",
        "what is this chat for",
    ],
    "master-cv-chat-edit": [
        "can I add a project to my cv from chat",
        "update my master cv in the chat",
        "can the chat edit my cv",
        "add a skill to my cv using chat",
    ],
    "apply-pack": [
        "how does the tailored cv work",
        "what is an apply pack",
        "how is the cover letter generated",
        "how do you make a cv for each job",
    ],
    "sources": [
        "which job boards do you use",
        "where do the jobs come from",
        "do you scrape indeed",
        "what sites are the listings from",
    ],
    "models": [
        "how do credits work",
        "which ai model do you use",
        "what do ai credits pay for",
        "can i change the model",
    ],
    "privacy": [
        "is my cv private",
        "is my data safe",
        "who can see my cv",
        "do you share my data with third parties",
    ],
    "track": [
        "what is the track page",
        "kanban board for applications",
        "how do i track my applications",
        "what is the pipeline view",
    ],
    "wrong-seniority": [
        "why am i seeing junior roles",
        "search shows juniors but i want senior",
        "results are too junior for me",
    ],
    "wrong-roles": [
        "search is showing irrelevant jobs",
        "jobs are not in my field",
        "the search results are wrong",
        "why do i get unrelated roles",
    ],
    "master-cv": [
        "how should i write my master cv",
        "what is a master resume",
        "what do i put in my master cv",
    ],
    "two-step": [
        "how do i turn on 2fa",
        "i lost my phone and cant sign in",
        "set up two step login",
        "lost my authenticator, how do i get back in",
    ],
    "ai-busy": [
        "why does it say the ai is busy",
        "model busy try again later",
        "ai is overloaded message",
    ],
    "countries-salary": [
        "how do i search germany and set salary",
        "add another country to my search",
        "where do i set my expected salary",
        "can i search jobs abroad",
    ],
    "career-change": [
        "i am switching career from qa to devops",
        "changing my stack",
        "i want to move to a new field",
    ],
    "cv-links": [
        "change the linkedin link on my cv",
        "update my github url on the cv",
        "wrong portfolio link on my cv",
    ],
}
# Must NOT be answered from the FAQ: off-topic, or job-specific questions the chat model should handle.
OUT = [
    "tell me a joke",
    "write python code to sort a list",
    "do i need a visa for germany",
    "what is the weather today",
    "rewrite my summary to sound better",
    "is this job a good fit for me",
    "how much does a senior engineer earn in london",
    "what is the capital of france",
    "what does this company do",
    "is the salary negotiable",
    "help me prepare for the interview",
    "write a cover letter for this role",
    "does this job offer remote work",
    "what should i say about my gap year",
    "summarise this job description",
    "recipe for pasta",
    "translate hello into german",
    "who is the ceo of this company",
    "how many years of experience do they want",
    "make it shorter",
]
CASES = [(q, fid) for fid, qs in IN.items() for q in qs] + [(q, None) for q in OUT]


def main() -> None:
    if "--keyword" in sys.argv:
        faq_rag._index_failed = True
    vector = faq_rag._get_vector_index() is not None
    mode = "vector" if vector else "keyword"
    n_in, n_out = sum(1 for _, e in CASES if e), sum(1 for _, e in CASES if not e)
    h1 = h3 = ok = wrong = miss = false = 0
    bad, best = [], {}
    for q, exp in CASES:
        got = faq_rag.answer_from_faq(q)
        gid = got["faq_ids"][0] if got and got.get("faq_ids") else None
        if vector:
            best[q] = faq_rag._vector_best(q)
        if exp:
            ids = [h["id"] for h in faq_rag.retrieve_faq(q, k=3)]
            h1 += ids[:1] == [exp]
            h3 += exp in ids
            if gid == exp:
                ok += 1
            elif gid:
                wrong += 1
                bad.append((q, exp, gid))
            else:
                miss += 1
                bad.append((q, exp, None))
        elif gid:
            false += 1
            bad.append((q, None, gid))
    print(
        f"mode: {mode}  cutoff: {faq_rag.VECTOR_MAX_DIST}\nhit@1 {pct(h1, n_in)} | hit@3 {pct(h3, n_in)}"
    )
    print(
        f"correct answer {pct(ok, n_in)}\nWRONG answer {pct(wrong, n_in)}\nmiss {pct(miss, n_in)}\nFALSE answer on out-of-scope {pct(false, n_out)}"
    )
    for q, e, g in bad:
        print(f"  FAIL {q!r}: expected {e}, got {g}")
    if vector:
        print("\ncutoff sweep (answer iff nearest FAQ distance <= cutoff):")
        print("  cutoff  correct  wrong  miss  false-answer")
        for thr in (0.7, 0.8, 0.9, 0.95, 1.0, 1.05, 1.1, 1.15):
            c = w = m = f = 0
            for q, exp in CASES:
                b = best[q]
                gid = b[0] if b and b[1] <= thr else None
                if exp:
                    c += gid == exp
                    w += bool(gid and gid != exp)
                    m += gid is None
                else:
                    f += gid is not None
            print(f"  {thr:<6}  {pct(c, n_in):<10} {w:<5}  {m:<4}  {pct(f, n_out)}")
    log_run(
        "faq",
        {
            "correct": ok / n_in,
            "wrong": wrong / n_in,
            "miss": miss / n_in,
            "false": false / n_out,
            "hit1": h1 / n_in,
        },
        mode,
    )


if __name__ == "__main__":
    main()
