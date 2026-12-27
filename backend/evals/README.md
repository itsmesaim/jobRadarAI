# RAG and chat evals

Run from `backend/`. Every run appends one line to `../eval_results/history.jsonl` so a change can be compared with the last run.

| Eval | Cost | Command | Measures |
|---|---|---|---|
| FAQ retrieval | embeddings only | `uv run python evals/faq_eval.py [--keyword]` | right/wrong/missed FAQ answer, false answers, cutoff sweep |
| Chat router | embeddings only | `uv run python evals/router_eval.py` | job questions hijacked by canned/FAQ/add-to-CV routes |
| JD chunk retrieval | embeddings only | `uv run python evals/jd_retrieval_eval.py` | must-have lines kept vs old head truncation |
| Chat end to end | model credits | `RATING_PROVIDER=deepseek LLM_PROVIDER=deepseek uv run python evals/chat_eval.py [--n 3] [case_id]` | refusals, hard rules, faithfulness judge |
| Chat answers, DeepEval | model credits | `uv run --extra evals python evals/deepeval_chat.py [--dry-run] [--halluc]` | faithfulness, relevancy, hallucination by a separate judge (`DEEPEVAL_JUDGE`), cost limit `DEEPEVAL_MAX_USD` |

The faithfulness judge is the same model family as the chat model, so treat it as a smoke alarm, not ground truth. Read the failing replies.
All test data is made up, except the optional `evals/private/master_cv.md` (gitignored, DeepEval only).
