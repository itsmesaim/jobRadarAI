import { expect, test } from "@playwright/test";

const answers: Record<string, unknown> = {
  "/auth/me": {
    id: "a",
    email: "boss@x.com",
    isAdmin: true,
    mfaEnabled: true,
    adminBasePath: "/adm",
  },
  "/adm/overview": {
    uptime_seconds: 60,
    users: { total: 1, new_7d: 0, active_24h: 0, active_7d: 0 },
    jobs: { total: 0, new_24h: 0 },
    ai: {
      spend_by_day: [{ day: "2026-12-30", cost_usd: 0, calls: 0 }],
      by_model: [],
      top_users: [],
    },
    credits: { remaining_tokens: 0, holders: 0 },
  },
  "/adm/health-report": {
    overall: "warn",
    database: { ok: true, ms: 1 },
    scheduler: { running: false },
    smtp: false,
    job_sources: {},
  },
  "/adm/billing": { providers: [] },
  "/adm/inbox": { open_count: 0, messages: [] },
};

test("the admin uses the whole window, keeps its menu while scrolling, and shows what is down in red", async ({
  page,
}) => {
  await page.route("http://api.test/**", (route) =>
    route.fulfill({
      json: answers[new URL(route.request().url()).pathname] ?? {},
      headers: { "Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*" },
    }),
  );
  await page.addInitScript(() => localStorage.setItem("token", "test-token"));
  await page.setViewportSize({ width: 1920, height: 400 });
  await page.goto("http://localhost:5198/");

  const down = page.getByRole("button", { name: /Background jobs are stopped/ });
  const color = (text: RegExp) =>
    page
      .getByRole("button", { name: text })
      .locator(".ad-todo-dot")
      .evaluate((el) => getComputedStyle(el).backgroundColor);
  await expect(down).toBeVisible();
  expect(await color(/Background jobs/)).not.toBe(await color(/Email sending/));

  await page.evaluate(() => scrollTo(0, 200));
  await expect.poll(() => page.evaluate(() => scrollY)).toBeGreaterThan(100);
  const menu = (await page.locator(".ad-side").boundingBox())!;
  expect([Math.round(menu.y), menu.height]).toEqual([0, 400]);

  const main = (await page.locator(".ad-main").boundingBox())!;
  expect(main.x + main.width).toBeGreaterThan(1890);
});
