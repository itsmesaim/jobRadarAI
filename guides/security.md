# Security

Intentional protections already in place: bcrypt password hashing, JWT with `token_version` invalidation and per-token expiry jitter (avoids many sessions expiring at the exact same instant), in-memory brute-force rate limiting on auth routes (only trusts `X-Forwarded-For` when the immediate peer is a loopback/private address, i.e. an actual local reverse proxy, not spoofable by a direct caller), all job routes scoped to `crawled_by == current user` (no IDOR), server-side admin email check, no email-enumeration on forgot-password, account deletion requires password re-entry, SSRF-guarded server-side URL fetch (rate-limited, 10/60s), atomic Mongo quota increments, `/docs` disabled when `DEBUG=false`, `.env` gitignored. Untrusted text handed to an LLM call (scraped job descriptions, uploaded CV text) is fenced (`services/prompt_safety.py`) with an explicit "this is data, not instructions" marker before being embedded in a prompt, applied at every LLM call site that embeds crawler-controlled or persisted text: main rating, apply-pack draft/critique/revision, the roast/fit-brief endpoints, calibration-notes summarization, and the apply-pack job title/company block. Every endpoint that calls an LLM checks the daily AI token quota first, including rating-feedback text cleanup and calibration-notes regeneration.

**Known risks / product limits**: CV text and job descriptions go to whichever LLM the user picked (default Mistral EU). OpenAI is still used for embeddings. Contact details are redacted before the CV is sent; the rest of the CV is not. JWT in `localStorage`. Rate limits and in-flight apply-pack tasks are in-memory (one uvicorn process; a restart drops an in-flight generate). A failed rating (for example a provider 429 that outlasts the retries) shows as 0/10 until it is retried. Apply-pack PDFs need Tectonic on the server. First pack can take several minutes on slow models (draft + ATS + revision). No formal DPA with any LLM provider. Not legal advice.

## The admin account

Public sign-up refuses `ADMIN_EMAIL`, and the account cannot delete itself. On a new server, make it with shell access:

```bash
cd backend
uv run python scripts/create_admin.py
```

An existing admin account needs nothing. After changing `ADMIN_EMAIL` to an address with no account, run the script again.

## Two-step sign-in

Users can turn on a 6-digit code from an authenticator app (TOTP). Admin accounts must have it. Set `MFA_ENCRYPTION_KEY` in the server `.env` before deploy (how to make one is in `backend/.env.example`). It encrypts each secret in the database. Without it nobody can set MFA up and the admin account cannot use the admin panel.

## Lost authenticator: how to reset on the server

Someone lost their phone and their recovery codes. On the server, with shell access only (there is no web route for this):

```bash
cd backend
uv run python scripts/reset_mfa.py their@email.example --confirm
```

It turns MFA off for that one account, deletes its recovery codes, and signs out every session. It prints one line and no secret, and it works even if `MFA_ENCRYPTION_KEY` is missing or wrong. Each reset is written to the `mfa_reset_log` collection. Without `--confirm` it changes nothing. After the reset the person signs in with their password and sets MFA up again (an admin is taken straight to the setup page).


---
