# What's new (December 2026)

## Countries
- One card per country in Settings, Job search. Each card has cities, an expected
  salary (amount, currency, per year or month), a sponsorship answer, a visa type
  and an on/off switch. Up to 8 countries and 5 cities each.
- Search, rating, the CV header and job chat use the card of the job's own country.
- Salary is never converted or guessed. A form answer is left blank if none is saved.
- Users who saved settings earlier see cards built from their old answers. No
  migration step. An old salary has no currency, so it must be entered again.

## Profile
- Experience levels: intern, graduate, junior, mid, senior.
- "Switching from / to" for a change of stack or field.
- "Tidy up" previews an AI rewrite of your notes. Saving no longer rewrites them.
- Company career links are checked when added.
- Sections say where they are used.
- Unsaved edits survive a CV upload. Flagship picks missing from the CV are marked.
- Plainer waiting messages while a CV or pack is being made.

## Limits
- Rate limits on saving settings and on model requests.
- Length limits on notes and model requests.

## Email links
- `ADMIN_URL` (new, optional): where admin email buttons open.
- Customer email links use `FRONTEND_URL`.

## Removed
- The "Job types" checkboxes. Nothing read them.

## Tests run
- Backend: 1377 passed (`cd backend && uv run --extra dev pytest -q`).
- Frontend: 25 passed, type check, `npm run build` and `npm run build:admin`.
- Settings screen checked in a browser at 1440px and 390px.
