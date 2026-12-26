# What's new (December 2026)

## New Settings and first-time setup
- Settings has seven sections: Profile, Job search, Countries and work rights, CV and
  documents, AI and credits, Notifications, Account. Each row shows its value; Edit
  opens that row only, with its own Save and Cancel. Nothing saves on its own.
- Leaving with an unsaved row asks first (a tab close, or a link inside the app).
  The browser Back button cannot be intercepted.
- Old links such as `/settings?group=search` still open the right section.
- New accounts go to `/welcome`: CV, role and level, countries, nationality.
  Anyone who is already ready is sent straight to the jobs page.
- "Ready to search" now means: a CV, a role, a level, a nationality, one active
  country, and for each active country (not Remote) its "Can you work there?" answer.
  The free-text visa status is no longer required. A blocked search says what is
  missing and opens `/welcome`.
- The Ready chip on Settings shows how many things are left and lists them.

## Install and errors
- The app can be installed from the browser (an "Install app" button; on iPhone, Add
  to Home Screen). There is no offline mode and no service worker, so a deploy is
  never served stale.
- Unknown addresses show "Page not found". A job that does not exist shows "Job not
  found". A crash shows "Something went wrong" with Reload, never a blank page.

## First visit and Help
- A new user is asked for a CV, then offered a six step walk through of Settings
  (it now follows the new sections).
  It can be skipped, and restarted from Help, "Show me around".
- Help lists what the app does, and common questions.

## Admin and AI models
- AI billing records amount, currency, VAT and total paid, and who was paid.
- Model prices can be entered in euro, with who sells the model, and are listed
  with the cost of one CV and cover letter.
- DeepSeek models can come from another host: `DEEPSEEK_BASE_URL`.

## Countries
- One row per country in Settings, Countries and work rights. Each card has cities, an expected
  salary (amount, currency, per year or month), a sponsorship answer, a visa type
  and an on/off switch. Up to 8 countries and 5 cities each.
- Search, rating, the CV header and job chat use the card of the job's own country.
- Salary is never converted or guessed. A form answer is left blank if none is saved.
- Users who saved settings earlier see cards built from their old answers. No
  migration step. An old salary has no currency, so it must be entered again.

## Profile
- "Links on your CV": correct or remove LinkedIn, GitHub and portfolio links.
  A new upload keeps your edits.
- Link addresses hidden behind a word or icon are now read from PDF, Word and ODT.
- A template preview that fails now says why and can be retried.
- Experience levels: intern, graduate, junior, mid, senior.
- "Switching from / to" for a change of stack or field.
- "Tidy up" previews an AI rewrite of your notes. Saving no longer rewrites them.
- Company career links are checked when added.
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
