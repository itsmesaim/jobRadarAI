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

describe("free credits", () => {
  for (const field of ["Free credits per day", "Free credits per month"]) {
    it.each(["", "0"])(`does not save ${field} set to "%s"`, async (value) => {
      render(<AdminCredits basePath="/adm" />);
      const input = screen.getByLabelText(field) as HTMLInputElement;
      await waitFor(() => expect(input.value).not.toBe(""));
      fireEvent.change(input, { target: { value } });
      fireEvent.click(screen.getByText("Save pricing"));
      await waitFor(() => expect(h.toast.error).toHaveBeenCalled());
      expect(h.adminApi.setCreditSettings).not.toHaveBeenCalled();
    });
  }

  it("saves real values", async () => {
    render(<AdminCredits basePath="/adm" />);
    const input = screen.getByLabelText("Free credits per day") as HTMLInputElement;
    await waitFor(() => expect(input.value).toBe("100"));
    fireEvent.click(screen.getByText("Save pricing"));
    await waitFor(() => expect(h.adminApi.setCreditSettings).toHaveBeenCalled());
  });
});
