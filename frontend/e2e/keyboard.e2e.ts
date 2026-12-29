import { expect, test, type Page } from "@playwright/test";

const job = { id: "j1", title: "Data Engineer", company: "Acme", status: "SAVED", score: 8 };

async function board(page: Page) {
  const answers: Record<string, unknown> = {
    "/auth/me": { id: "u1", name: "Riley", onboarding_completed: true, email_verified: true },
    "/cv/me": { filename: "cv.pdf", structured: { name: "Riley", skills: [] } },
    "/jobs": { jobs: [job], total: 1, pages: 1 },
    "/jobs/rate-all/quote": { jobs: 1, credits: 4 },
  };
  await page.route("http://api.test/**", (route) =>
    route.fulfill({
      json: answers[new URL(route.request().url()).pathname] ?? {},
      headers: { "Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*" },
    }),
  );
  await page.addInitScript(() => {
    localStorage.setItem("token", "test-token");
    localStorage.setItem("jobradar_welcomed", "1"); // no first-run tour over the board
  });
  await page.goto("/kanban");
  await expect(page.getByRole("button", { name: /Data Engineer at Acme/ })).toBeVisible();
}

/** Keyboard only: no click, so the browser treats the focus as keyboard focus. */
async function tabTo(page: Page, name: string | RegExp) {
  const target = page.getByRole("button", { name });
  for (let i = 0; i < 40; i++) {
    await page.keyboard.press("Tab");
    if (await target.evaluate((el) => el === document.activeElement)) return target;
  }
  throw new Error(`Tab never reached ${name}`);
}

test("a button shows a focus ring", async ({ page }) => {
  await board(page);
  const button = await tabTo(page, "Score these jobs again");
  await expect(button).toHaveCSS("outline-style", "solid");
  await expect(button).toHaveCSS("outline-width", "2px");
});

test("a popup keeps focus, closes on Escape and gives focus back", async ({ page }) => {
  await board(page);
  const opener = await tabTo(page, "Score these jobs again");
  await page.keyboard.press("Enter");
  const popup = page.getByRole("dialog");
  await expect(popup).toBeVisible();
  for (let i = 0; i < 5; i++) {
    await page.keyboard.press("Tab");
    expect(await popup.evaluate((el) => el.contains(document.activeElement))).toBe(true);
  }
  await page.keyboard.press("Escape");
  await expect(popup).toBeHidden();
  await expect(opener).toBeFocused();
});

test("Enter opens a card on the board", async ({ page }) => {
  await board(page);
  await tabTo(page, /Data Engineer at Acme/);
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/jobs\/j1$/);
});
