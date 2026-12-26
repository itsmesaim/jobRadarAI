// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { SearchUsage } from "../types";

const h = vi.hoisted(() => ({
  adminApi: { searchUsage: vi.fn(), searchRequests: vi.fn(), saveSearchSettings: vi.fn() },
}));
vi.mock("../api", () => h);
vi.mock("react-hot-toast", () => ({
  toast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }),
}));

import { JSearchUsagePage } from "./JSearchUsage";

const usage = (over: Partial<SearchUsage> = {}): SearchUsage => ({
  month: "2026-12",
  month_reset: "calendar month",
  key_set: true,
  requests_used: 40,
  requests_failed: 2,
  free_used: 40,
  free_cap: 200,
  free_left: 160,
  paid_used: 0,
  spend_usd: 0,
  total_cap: 1000,
  allow_paid: false,
  per_user_daily_limit: 10,
  warn_at: 0.8,
  warning: false,
  days_left: 20,
  per_day_allowance: 8,
  run_out_date: null,
  needed_per_month: { "1": 31, "3": 93, "5": 155 },
  ...over,
});
const row = {
  id: "1", at: "2026-12-10T09:00:00Z", user_id: "u", user_email: "ann@example.com",
  location: "Dublin, Ireland", query: "Dev in Dublin, Ireland", trigger: "manual" as const,
  ok: true, status: 200, jobs_returned: 5, jobs_new: 2, tier: "free" as const, cost_usd: 0,
}; // prettier-ignore

const mount = () => render(<JSearchUsagePage basePath="/adm" />);

beforeEach(() => {
  vi.clearAllMocks();
  h.adminApi.searchUsage.mockResolvedValue(usage());
  h.adminApi.searchRequests.mockResolvedValue({ total: 1, requests: [row] });
  h.adminApi.saveSearchSettings.mockResolvedValue({});
});
afterEach(cleanup);

describe("JSearch usage page", () => {
  it("shows requests per month, the log row, and how long the free requests last", async () => {
    mount();
    expect(await screen.findByText("40 of 200")).toBeTruthy();
    expect(screen.getByText(/160 free left. 2 failed/)).toBeTruthy();
    expect(screen.getByText("1 location")).toBeTruthy();
    expect(screen.getByText("93 of 200")).toBeTruthy();
    expect(screen.getByText("155 of 200")).toBeTruthy();
    expect(await screen.findByText("ann@example.com")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("warns at 80% and when the key is missing", async () => {
    h.adminApi.searchUsage.mockResolvedValue(
      usage({ warning: true, requests_used: 170, free_left: 30 }),
    );
    mount();
    expect(await screen.findByText(/85% of this month's free requests are used/)).toBeTruthy();
    cleanup();
    h.adminApi.searchUsage.mockResolvedValue(usage({ key_set: false }));
    mount();
    expect(await screen.findByText(/JSearch is not connected yet/)).toBeTruthy();
  });

  it("says on the page when the monthly limit is reached, so no mail is needed", async () => {
    h.adminApi.searchUsage.mockResolvedValue(
      usage({ warning: true, requests_used: 200, free_left: 0 }),
    );
    mount();
    expect(await screen.findByText(/monthly request limit is reached/)).toBeTruthy();
    expect(screen.queryByText(/free requests are used/)).toBeNull();
  });

  it("filters the log by user and kind", async () => {
    mount();
    await screen.findByText("ann@example.com");
    fireEvent.change(screen.getByLabelText("User"), { target: { value: "ann" } });
    fireEvent.change(screen.getByLabelText("Kind"), { target: { value: "paid" } });
    await waitFor(() =>
      expect(h.adminApi.searchRequests).toHaveBeenLastCalledWith("/adm", {
        skip: 0, limit: 50, user: "ann", tier: "paid",
      }),
    ); // prettier-ignore
  });

  it("saves the settings, paid off by default, and shows the server's refusal", async () => {
    mount();
    const paid = (await screen.findByLabelText(/Allow paid requests/)) as HTMLInputElement;
    expect(paid.checked).toBe(false);
    fireEvent.change(screen.getByLabelText("Monthly total"), { target: { value: "50" } });
    h.adminApi.saveSearchSettings.mockRejectedValue({
      response: { data: { detail: "The monthly total cannot be below the free requests." } },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
    expect(await screen.findByText(/cannot be below the free requests/)).toBeTruthy();
    h.adminApi.saveSearchSettings.mockResolvedValue({});
    fireEvent.change(screen.getByLabelText("Monthly total"), { target: { value: "400" } });
    fireEvent.click(paid);
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() =>
      expect(h.adminApi.saveSearchSettings).toHaveBeenLastCalledWith("/adm", {
        monthly_free_cap: 200, monthly_total_cap: 400, per_user_daily_limit: 10, allow_paid: true,
      }),
    ); // prettier-ignore
  });
});
