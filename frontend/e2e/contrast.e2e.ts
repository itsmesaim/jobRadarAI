import { expect, test, type Page } from "@playwright/test";

/** Light mode: every text on the page against the background really behind it, 4.5:1 or more. */

const CORS = { "Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*" };
const ago = (days: number) => new Date(Date.now() - days * 86_400_000).toISOString();
const STATUSES = [
  "NEW",
  "SAVED",
  "APPLIED",
  "INTERVIEWING",
  "OFFER",
  "REJECTED",
  "FOLLOWUP",
  "HALF_APPLIED",
];
const job = {
  id: "j0",
  title: "Data Engineer",
  company: "Acme",
  location: "Dublin",
  url: "https://acme.example/1",
  source: "jsearch",
  status: "NEW",
  score: 8,
  verdict: "A good match.",
  work_rights_note: "The post does not mention sponsorship.",
  full_text:
    "About the role\n\nRequirements\n- Python\n- Spark\n\n" + "Build pipelines. ".repeat(40),
  matched_strengths: ["Python", "SQL"],
  gaps: ["[Essential] Spark", "Kafka"],
  crawled_at: ago(2),
  posted_at: ago(3),
  posted_at_actual: ago(3),
  rated_at: ago(1),
  rated_by_model: "openai:gpt-test",
  age_days: 3,
  age_basis: "posted",
  age_bucket: "fresh",
  salary_text: "60,000 to 70,000 EUR a year",
  apply_pack_ready: true,
  apply_pack_ats: {
    alignment_pct: 80,
    matched: ["Python"],
    missing: ["Spark"],
    fixes: ["Added SQL"],
    user_questions: ["When can you start the role?"],
    warnings: ["Check the dates."],
    gaps_and_prep: ["Read about Spark."],
    coverage: {
      total: 3,
      in_cv: ["Python"],
      in_letter: ["SQL"],
      cv_pct: 40,
      letter_pct: 60,
      combined_pct: 80,
      missed_but_in_master: ["SQL"],
      true_gaps: ["Spark"],
    },
  },
};
const jobs = [
  ...[9, 7, 5, 2, 8, 6, 4, null].map((score, i) => ({
    ...job,
    id: `j${i}`,
    score,
    status: STATUSES[i],
    status_at: ago(20),
    needs_followup: i === 2,
    age_bucket: i % 2 ? "aging" : "fresh",
  })),
  { ...job, id: "j8", auto_reject: true, score: 1, verdict: "No sponsorship." },
  { ...job, id: "j9", insufficient_info: true, short_preview: true, score: null },
  { ...job, id: "j10", listing_closed: true, closes_at: ago(-2), years_asked: 9 },
];
const market = {
  country: "Ireland",
  cities: ["Dublin"],
  active: true,
  sponsorship: "needed",
  visa_type: "Stamp 1G",
  salary_amount: 60000,
  salary_currency: "EUR",
  salary_period: "year",
};
const chat = [
  { role: "user", content: "Is this a good match?" },
  {
    role: "assistant",
    content: "**Yes.** You know `Python`.\n\n- SQL\n- [Acme](https://a.example)",
  },
];
const answers: Record<string, unknown> = {
  "/auth/me": {
    id: "u1",
    name: "Riley",
    email: "riley@example.com",
    onboarding_completed: true,
    email_verified: true,
    usage: { searches_used: 2, ratings_used: 9, search_limit: 3, rating_limit: 10 },
  },
  "/cv/me": {
    filename: "cv.pdf",
    uploaded_at: ago(3),
    structured: {
      name: "Riley",
      email: "riley@example.com",
      summary: "Engineer",
      skills: ["Python", "SQL"],
      parse_warnings: ["Check the dates at Acme."],
      experience: [{ title: "Engineer", company: "Acme", start: "2020", end: "2024", bullets: [] }],
      projects: [{ name: "Alpha", description: "A tool", tech: ["Go"], url: null }],
      education: [],
    },
  },
  "/jobs": { jobs, total: jobs.length, pages: 1, account_total: 30, old_total: 4, old_new: 2 },
  "/jobs/j0": job,
  "/jobs/j0/chat": { messages: chat },
  "/jobs/apply-packs": { jobs: [{ ...job, cv_generated_at: ago(1) }] },
  "/jobs/rate-all/quote": { jobs: 1, credits: 4 },
  "/users/preferences": {
    primary_role: "Data Engineer",
    secondary_roles: ["Analyst"],
    key_skills: ["Python"],
    about_me: "Engineer",
    markets: [market, { ...market, country: "Canada", active: false }],
    avoid_industries: ["Gambling"],
    work_mode: { remote: true, hybrid: false, onsite: false },
    ats_boards: ["greenhouse:acme"],
    email_reminders_enabled: true,
    reminder_hours: [9],
    timezone: "Europe/Dublin",
  },
  "/users/skill-overrides": { overrides: [] },
  "/users/ai-models": { models: [] },
  "/users/faq": { items: [] },
  "/users/notifications": { notifications: [] },
  "/users/cv-templates": { templates: [] },
  "/users/data-summary": {
    roast: "You have one CV.",
    legal_note: "You can ask for your data.",
    account: { name: "Riley", email: "riley@example.com", created_at: ago(9) },
    cv: {
      filename: "cv.pdf",
      uploaded_at: ago(3),
      skills_count: 2,
      experience_count: 1,
      projects_count: 1,
      education_count: 0,
      has_raw_text: true,
    },
    preferences: {
      has_preferences: true,
      locations_count: 1,
      skills_count: 1,
      about_me_chars: 8,
      has_work_authorization: true,
    },
    skill_overrides_count: 0,
    jobs: { total: 11, rated: 9, manual: 0, listed: 10, hidden: 1 },
    usage: { searches_used: 2, ratings_used: 9, search_limit: 3, rating_limit: 10 },
    stored_items: [{ key: "cv", label: "Your CV", stored: true }],
    third_party_services: ["OpenAI scores jobs"],
  },
  "/announcements/active": {
    announcements: [
      { id: "a1", kind: "downtime", title: "Maintenance", body: "Tonight", message: "Tonight" },
    ],
  },
};

const ADMIN = "http://localhost:5198/";
const adminAnswers: Record<string, unknown> = {
  "/auth/me": { id: "a", email: "b@x.com", isAdmin: true, mfaEnabled: true, adminBasePath: "/adm" },
  "/adm/overview": {
    uptime_seconds: 60,
    users: { total: 4, new_7d: 1, active_24h: 1, active_7d: 2 },
    jobs: { total: 9, new_24h: 1 },
    ai: {
      spend_by_day: [
        { day: "2026-12-29", cost_usd: 1, calls: 4 },
        { day: "2026-12-30", cost_usd: 2, calls: 8 },
      ],
      by_model: [{ provider: "openai", model: "gpt-test", cost_usd: 2, calls: 8 }],
      top_users: [{ user_id: "u1", email: "riley@example.com", cost_usd: 1, calls: 3 }],
    },
    credits: { remaining_tokens: 1000, holders: 2 },
  },
  "/adm/health-report": {
    overall: "warn",
    database: { ok: true, ms: 1 },
    scheduler: { running: false },
    smtp: false,
    providers: { openai: true, groq: false },
    job_sources: { jsearch: true, jooble: false },
    crawl_failures_24h: 2,
    search_cache: { hits: 1, misses: 2 },
    commits: [{ hash: "abc1234", subject: "Fix", at: ago(1) }],
    billing: [
      { provider: "openai", status: "low", remaining_usd: 1 },
      { provider: "groq", status: "untracked", remaining_usd: null },
    ],
  },
  "/adm/billing": {
    prices: [],
    subscriptions: [],
    credit_alerts: { catalog_unpriced: ["groq/x"], unpriced_in_use: [], below_cost: [] },
    providers: ["ok", "low", "empty", "untracked"].map((status, i) => ({
      provider: ["openai", "groq", "gemini", "mistral"][i],
      status,
      paid_usd: 10,
      spent_usd: 9,
      remaining_usd: 1,
      low_usd: 2,
      topups: [],
      paid_totals: {},
      week_cost_usd: 1,
      month_cost_usd: 2,
      per_day_usd: 0.1,
      runway_days: 10,
      unpriced_models: [],
    })),
  },
  "/adm/mail/log": {
    mail: [true, false].map((ok, i) => ({
      id: `${i}`,
      to: "riley@example.com",
      subject: "Hello",
      kind: "admin",
      ok,
      at: ago(1),
    })),
  },
  "/adm/plans": {
    free: { free_daily_credits: 100, free_monthly_credits: 1000, searches: 3, users: 4 },
    plans: [
      {
        id: "p",
        name: "Plus",
        daily_credits: 9,
        monthly_credits: 90,
        searches: 5,
        price_usd: 5,
        users: 1,
      },
    ],
    unlimited: [{ id: "u1", email: "riley@example.com", until: null, month_cost_usd: 1 }],
    total_users: 4,
    credit_cost_usd: 0.001,
    pack_credits: 20,
  },
  "/adm/promos": {
    promos: [-1, 1].map((days, i) => ({
      id: `${i}`,
      name: "Gift",
      kind: "credits",
      amount: 100,
      audience: "all",
      code: "GIFT",
      starts_at: ago(3),
      ends_at: ago(days),
      max_people: 10,
      claimed: 1,
      stopped: false,
    })),
  },
  "/adm/earnings": {
    revenue_usd: 5,
    ai_cost_usd: 9,
    left_usd: -4,
    month: { revenue_usd: 5, ai_cost_usd: 1, job_plans_usd: 1, left_usd: 3 },
    payers: [
      {
        user_id: "u1",
        name: "Riley",
        email: "riley@example.com",
        paid_usd: 5,
        payments: 1,
        used_pct: 50,
        credits_used: 50,
        credits_bought: 100,
        credits_left: 50,
        left_usd: 4,
        ai_cost_usd: 1,
      },
    ],
    recent: [{ email: "riley@example.com", paid_usd: 5, credits: 100, note: "Cash", at: ago(1) }],
  },
  "/adm/search-usage": {
    month: "2026-12",
    month_reset: "calendar month",
    key_set: true,
    requests_used: 180,
    requests_failed: 2,
    free_used: 180,
    free_cap: 200,
    free_left: 20,
    paid_used: 0,
    spend_usd: 0,
    total_cap: 1000,
    allow_paid: false,
    per_user_daily_limit: 10,
    warn_at: 0.8,
    warning: true,
    days_left: 20,
    per_day_allowance: 1,
    run_out_date: "2026-12-20",
    needed_per_month: { "1": 31, "3": 93, "5": 255 },
  },
  "/adm/search-requests": {
    total: 2,
    requests: [true, false].map((ok, i) => ({
      id: `${i}`,
      at: ago(1),
      user_id: "u",
      user_email: "riley@example.com",
      location: "Dublin, Ireland",
      query: "Dev in Dublin",
      trigger: "manual",
      ok,
      status: ok ? 200 : 500,
      jobs_returned: 5,
      jobs_new: 2,
      tier: ok ? "free" : "paid",
      cost_usd: 0,
    })),
  },
  "/adm/ai-providers": {
    providers: [
      { provider: "openai", has_key: true, enabled: true },
      { provider: "groq", has_key: true, enabled: false },
      { provider: "gemini", has_key: false, enabled: false },
    ],
  },
  "/adm/system-log": {
    audit: [{ at: ago(1), admin: "b@x.com", action: "plan_change", detail: "Plus" }],
    mail: [{ at: ago(1), admin: "b@x.com", subject: "Hello", recipients: 2 }],
    failed_crawls: [
      { at: ago(1), email: "riley@example.com", errors: [{ source: "jsearch", kind: "timeout" }] },
    ],
    source_alerts: [{ day: ago(1), source: "jsearch", kind: "blocked" }],
  },
  "/adm/inbox": {
    open_count: 1,
    messages: ["open", "done"].map((status, i) => ({
      id: `m${i}`,
      status,
      kind: "help",
      name: "Riley",
      email: "riley@example.com",
      subject: "Help",
      message: "Please help",
      body: "Please help",
      created_at: ago(1),
      replies: [],
    })),
  },
  "/adm/announcements": {
    announcements: [true, false].map((active, i) => ({
      id: `n${i}`,
      active,
      kind: "info",
      title: "New",
      body: "Something new",
      created_at: ago(1),
    })),
  },
  "/adm/users": {
    users: [3, 1].map((used, i) => ({
      id: `u${i}`,
      name: "Riley",
      email: "riley@example.com",
      created_at: ago(9),
      last_active_at: ago(i * 5),
      searches_used: used,
      search_limit: 3,
      ratings_used: 1,
      rating_limit: 10,
      topup_credits_remaining: i * 50,
      admin_notes: "Friend",
      suspended: i === 0,
    })),
    total: 2,
  },
};

/** What a page threw: a half-drawn page would pass with its texts unchecked. */
const crashes = new WeakMap<Page, string[]>();

async function open(page: Page, url: string, api: Record<string, unknown>, token = true) {
  const thrown: string[] = [];
  crashes.set(page, thrown);
  page.on("pageerror", (e) => thrown.push(e.message));
  await page.route("http://api.test/**", (route) => {
    const at = new URL(route.request().url());
    const one = at.pathname === "/jobs" && at.searchParams.get("job_id");
    return route.fulfill({
      json: one ? { jobs: [job], total: 1, pages: 1 } : (api[at.pathname] ?? {}),
      headers: CORS,
    });
  });
  await page.emulateMedia({ colorScheme: "light", reducedMotion: "reduce" });
  await page.addInitScript((signedIn) => {
    localStorage.setItem("theme", "light");
    if (signedIn) localStorage.setItem("token", "test-token");
    localStorage.setItem("jobradar_welcomed", "1");
  }, token);
  await page.goto(url);
  await page.waitForLoadState("networkidle");
}

/** Texts under 4.5:1. Colours are blended through every see-through layer and opacity; on a
 *  gradient the worst stop counts. Disabled controls are left out, as WCAG does. */
function poorText(page: Page) {
  return page.evaluate(() => {
    type Rgba = [number, number, number, number];
    for (const a of document.getAnimations()) {
      try {
        a.finish();
      } catch {
        a.cancel(); // endless ones cannot finish
      }
    }
    const pen = document.createElement("canvas").getContext("2d", { willReadFrequently: true })!;
    const seen = new Map<string, Rgba>();
    const parse = (color: string): Rgba => {
      if (!seen.has(color)) {
        pen.clearRect(0, 0, 1, 1);
        pen.fillStyle = color;
        pen.fillRect(0, 0, 1, 1);
        const [r, g, b, a] = pen.getImageData(0, 0, 1, 1).data;
        seen.set(color, [r, g, b, a / 255]);
      }
      return seen.get(color)!;
    };
    const over = (top: Rgba, under: Rgba, alpha = 1): Rgba => {
      const a = top[3] * alpha;
      return [0, 1, 2].map((i) => top[i] * a + under[i] * (1 - a)).concat(1) as Rgba;
    };
    const luminance = (c: Rgba) =>
      c
        .slice(0, 3)
        .map((v) => v / 255)
        .map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4))
        .reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i], 0);
    const ratio = (a: Rgba, b: Rgba) => {
      const [low, high] = [luminance(a), luminance(b)].sort((x, y) => x - y);
      return (high + 0.05) / (low + 0.05);
    };
    const COLOR = /(?:rgba?|color|oklab|oklch|lab|hsla?)\([^()]*\)/g;

    /** What is behind the element, and the element's text on it, for each gradient stop. */
    const pairs = (el: Element, color: string): [Rgba, Rgba][] => {
      const chain: Element[] = [];
      for (let e: Element | null = el; e; e = e.parentElement) chain.unshift(e);
      const me = el.getBoundingClientRect();
      const [x, y] = [me.left + me.width / 2, me.top + me.height / 2];
      // Opacity fades a whole subtree into what was behind it, so go in from the outside.
      const walk = (i: number, behind: Rgba): [Rgba, Rgba][] => {
        if (i === chain.length) return [[over(parse(color), behind), behind]];
        const style = getComputedStyle(chain[i]);
        // Text can hang out of a parent's box, as the landing page's caption does.
        const b = chain[i].getBoundingClientRect();
        const inside = i < 2 || (x >= b.left && x <= b.right && y >= b.top && y <= b.bottom);
        const own = inside ? over(parse(style.backgroundColor), behind) : behind;
        const stops = ((inside && style.backgroundImage.match(COLOR)) || []).map((c) =>
          over(parse(c), own),
        );
        const opacity = Number(style.opacity);
        return (stops.length ? stops : [own]).flatMap((b) =>
          walk(i + 1, b).map(
            ([t, g]) =>
              [
                over([t[0], t[1], t[2], 1], behind, opacity),
                over([g[0], g[1], g[2], 1], behind, opacity),
              ] as [Rgba, Rgba],
          ),
        );
      };
      return walk(0, [255, 255, 255, 1]);
    };

    const poor = new Set<string>();
    let checked = 0;
    for (const el of document.querySelectorAll("body *")) {
      const box = el.getBoundingClientRect();
      if (!box.width || !box.height || el.closest(":disabled, [aria-disabled=true], svg")) continue;
      if (!el.checkVisibility({ opacityProperty: true, visibilityProperty: true })) continue;
      const field = el as HTMLInputElement;
      const typed = el.matches("input:not([type=checkbox], [type=radio], [type=range]), textarea");
      const words = typed
        ? field.value || field.placeholder
        : [...el.childNodes].map((n) => (n.nodeType === 3 ? n.textContent : "")).join(" ");
      if (!/[\p{L}\p{N}]/u.test(words ?? "")) continue;
      checked++;
      const hint = typed && !field.value ? "::placeholder" : undefined;
      const worst = Math.min(
        ...pairs(el, getComputedStyle(el, hint).color).map(([t, b]) => ratio(t, b)),
      );
      if (worst < 4.5)
        poor.add(
          `${worst.toFixed(2)} ${el.tagName.toLowerCase()}.${el.className} "${words!.trim().slice(0, 40)}"`,
        );
    }
    return { checked, poor: [...poor] };
  });
}

async function expectReadable(page: Page) {
  await page.waitForTimeout(300);
  const { checked, poor } = await poorText(page);
  expect(crashes.get(page), "the page crashed").toEqual([]);
  expect(checked, "no text was checked").toBeGreaterThan(0);
  expect.soft(poor, page.url()).toEqual([]);
}

const PUBLIC = ["/", "/login", "/login?mode=register", "/forgot-password"];
PUBLIC.push("/reset-password?token=x", "/privacy", "/terms", "/cookies", "/nowhere");
for (const url of PUBLIC)
  test(`light text can be read on ${url}`, async ({ page }) => {
    await open(page, url, {}, false);
    await expectReadable(page);
  });

for (const url of ["/", "/kanban", "/welcome"])
  test(`light text can be read on ${url}, signed in`, async ({ page }) => {
    await open(page, url, answers);
    await expectReadable(page);
  });

const SECTIONS = ["profile", "job-search", "countries", "documents", "ai", "notifications"];
for (const section of [...SECTIONS, "account"])
  test(`light text can be read in the ${section} settings`, async ({ page }) => {
    await open(page, `/settings?section=${section}`, answers);
    await expectReadable(page);
  });

test("light text can be read in the weaker matches and a country being edited", async ({
  page,
}) => {
  await open(page, "/", answers);
  await page.getByRole("button", { name: /weaker matches/ }).click();
  await expectReadable(page);
  await page.goto("/settings?section=countries");
  await page.getByRole("button", { name: /Edit/ }).nth(1).click();
  await expect(page.getByRole("button", { name: "Save" })).toBeVisible();
  await expectReadable(page);
});

test("light text can be read on the job page, its tools and its chat", async ({ page }) => {
  await open(page, "/jobs/j0", answers);
  await expect(page.getByText("Must have")).toBeVisible();
  await expectReadable(page);
  await page.getByRole("button", { name: /Open tools/ }).click();
  await expectReadable(page);
  await page.setViewportSize({ width: 390, height: 664 });
  await page.goto("/jobs/j0");
  await page
    .getByRole("tab", { name: /Chat/ })
    .or(page.getByRole("button", { name: /^Chat/ }))
    .first()
    .click();
  await expectReadable(page);
});

const VIEWS = ["overview", "users", "inbox", "mail", "news", "plans", "models", "billing"];
for (const view of [...VIEWS, "earnings", "ai", "health", "jsearch", "log"])
  test(`light text can be read in the admin's ${view} page`, async ({ page }) => {
    await open(page, `${ADMIN}#${view}`, adminAnswers);
    await expectReadable(page);
  });
