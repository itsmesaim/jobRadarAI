// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({
  adminApi: {
    creditSettings: vi.fn(),
    priceSuggestions: vi.fn(),
    creditReport: vi.fn(),
    setCreditSettings: vi.fn(),
  },
  toast: { success: vi.fn(), error: vi.fn() },
}));
vi.mock("../api", () => ({ adminApi: h.adminApi }));
vi.mock("react-hot-toast", () => ({ toast: h.toast }));

import { AdminCredits } from "./AdminCredits";

beforeEach(() => {
  vi.clearAllMocks();
  h.adminApi.creditSettings.mockResolvedValue({
    margin_pct: 30,
    credit_value_usd: 0.0005,
    free_daily_credits: 100,
    free_monthly_credits: 1000,
  });
  h.adminApi.priceSuggestions.mockResolvedValue({ rows: [] });
  h.adminApi.creditReport.mockResolvedValue(null);
  h.adminApi.setCreditSettings.mockResolvedValue({});
});
afterEach(cleanup);

describe("credit pricing", () => {
  it("saves the margin and value and leaves the free tier alone", async () => {
    render(<AdminCredits basePath="/adm" />);
    const input = screen.getByLabelText("Margin (%)") as HTMLInputElement;
    await waitFor(() => expect(input.value).toBe("30"));
    fireEvent.change(input, { target: { value: "40" } });
    fireEvent.click(screen.getByText("Save pricing"));
    await waitFor(() =>
      expect(h.adminApi.setCreditSettings).toHaveBeenCalledWith("/adm", {
        margin_pct: 40,
        credit_value_usd: 0.0005,
      }),
    );
  });

  it("also lists a model that has a price but is not in the suggestions", async () => {
    render(
      <AdminCredits
        basePath="/adm"
        part="prices"
        prices={[{ provider: "openai", model: "old-model", input_per_m: 1, output_per_m: 2 }]}
      />,
    );
    expect(await screen.findByText("old-model")).toBeTruthy();
  });
});
