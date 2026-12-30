import { expect, test, type Page } from "@playwright/test";

const CORS = { "Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*" };
const questions = ["Do you hold a full driving licence?", "When can you start the role?"];
const job = {
  id: "j0",
  title: "Data Engineer",
  company: "Acme",
  location: "Dublin",
  url: "https://acme.example/1",
  status: "NEW",
  score: 8,
  verdict: "A good match.",
  full_text: "Build pipelines. ".repeat(80),
  matched_strengths: ["Python"],
  gaps: ["Spark"],
  apply_pack_ready: true,
  apply_pack_ats: {
    alignment_pct: 80,
    matched: [],
    missing: [],
    fixes: [],
    user_questions: questions,
  },
};
const jobs = Array.from({ length: 20 }, (_, i) => ({
  ...job,
  id: `j${i}`,
  title: `Job number ${i}`,
}));

async function openTools(page: Page) {
  await page.route("http://api.test/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    const answers: Record<string, unknown> = {
      "/auth/me": { id: "u1", name: "Riley", onboarding_completed: true, email_verified: true },
      "/cv/me": { filename: "cv.pdf", structured: { name: "Riley", skills: [] } },
      "/jobs": { jobs, total: 20, pages: 1 },
      "/jobs/j0": job,
      "/jobs/j0/chat": { messages: [] },
    };
    const one = new URL(route.request().url()).searchParams.get("job_id");
    return route.fulfill({
      json: one ? { jobs: [job], total: 1, pages: 1 } : (answers[path] ?? {}),
      headers: CORS,
    });
  });
  await page.addInitScript(() => {
    localStorage.setItem("token", "test-token");
    localStorage.setItem("jobradar_welcomed", "1");
  });
  await page.goto("/jobs/j0");
  await page.getByRole("button", { name: /Open tools/ }).click();
  await page.waitForTimeout(400); // the slide is 0.24 s
}

for (const [width, height] of [
  [1366, 640],
  [1280, 560],
  [1920, 1000],
  [390, 664],
] as const)
  test(`no part of Tools lies over another at ${width}x${height}`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await openTools(page);
    const covered = await page.evaluate(() => {
      const actions = document.querySelector(".job-chat-actions")!.getBoundingClientRect();
      const rest = [...document.querySelectorAll(".job-chat-rail > *:not(.job-chat-actions)")];
      return rest
        .filter((el) => {
          const box = el.getBoundingClientRect();
          return box.height > 0 && box.bottom > actions.top + 1 && box.top < actions.bottom - 1;
        })
        .map((el) => el.className);
    });
    expect(covered).toEqual([]);
  });

for (const [width, height] of [
  [1366, 640],
  [800, 700],
  [390, 664],
] as const)
  test(`a message covers no heading, button bar or chat box at ${width}x${height}`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height });
    await openTools(page);
    await page.route("**/jobs/j0/rate", (r) =>
      r.fulfill({ status: 500, json: { detail: "Could not score this job" }, headers: CORS }),
    );
    await page.getByRole("button", { name: "Score again" }).click();
    const toast = page.locator(".app-toast").first();
    await expect(toast).toBeVisible();
    await page.waitForTimeout(400); // fade in
    const covered = await toast.evaluate((el) => {
      const a = el.getBoundingClientRect();
      const parts = "h1, h2, .nav, .mobile-bottom-nav, .job-chat-bar, .job-chat-composer-box";
      return [...document.querySelectorAll(parts)]
        .filter((other) => {
          const b = other.getBoundingClientRect();
          return (
            b.height > 0 &&
            !other.closest(".job-chat-rail") &&
            a.left < b.right &&
            a.right > b.left &&
            a.top < b.bottom &&
            a.bottom > b.top
          );
        })
        .map((other) => other.className || other.tagName);
    });
    expect(covered).toEqual([]);
  });
