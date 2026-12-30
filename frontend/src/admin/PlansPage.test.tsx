// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({
  adminApi: {
    plans: vi.fn(),
    promos: vi.fn(),
    createPromo: vi.fn(),
    creditSettings: vi.fn(),
    setCreditSettings: vi.fn(),
  },
  toast: { success: vi.fn(), error: vi.fn() },
}));
vi.mock("../api", () => ({ adminApi: h.adminApi }));
vi.mock("react-hot-toast", () => ({ toast: h.toast }));

import { PlansPage, highestCost, offerState, type Offer } from "./PlansPage";

const offer = (over: Partial<Offer> = {}): Offer => ({
  id: "1", name: "Gift", kind: "credits", amount: 100, audience: "all", code: null,
  starts_at: "2026-12-30T10:00:00", ends_at: "2026-12-30T14:00:00", max_people: 10,
  claimed: 0, stopped: false, ...over,
}); // prettier-ignore

beforeEach(() => {
  vi.clearAllMocks();
  h.adminApi.plans.mockResolvedValue({
    free: { free_daily_credits: 100, free_monthly_credits: 1000, searches: 3, users: 4 },
    plans: [],
    unlimited: [],
    total_users: 4,
    credit_cost_usd: 0.001,
    pack_credits: 20,
  });
  h.adminApi.promos.mockResolvedValue({ promos: [] });
  h.adminApi.createPromo.mockResolvedValue({});
  h.adminApi.creditSettings.mockResolvedValue({ margin_pct: 30, credit_value_usd: 0.0005 });
  h.adminApi.setCreditSettings.mockResolvedValue({});
});
afterEach(cleanup);

describe("offers", () => {
  it("reads the server's times as UTC", () => {
    const at = (t: string) => Date.parse(`2026-12-30T${t}:00Z`);
    expect(offerState(offer(), at("09:00"))).toBe("planned");
    expect(offerState(offer(), at("12:00"))).toBe("live");
    expect(offerState(offer(), at("14:00"))).toBe("ended");
    expect(offerState(offer({ stopped: true }), at("12:00"))).toBe("ended");
  });

  it("knows the highest cost, and says when it cannot", () => {
    const data = { credit_cost_usd: 0.001, pack_credits: 20 };
    expect(highestCost({ kind: "credits", amount: 100, people: 10 }, data)).toBeCloseTo(1);
    expect(highestCost({ kind: "pack", amount: 1, people: 10 }, data)).toBeCloseTo(0.2);
    expect(
      highestCost({ kind: "pack", amount: 1, people: 10 }, { ...data, pack_credits: null }),
    ).toBeNull();
  });

  it("starts an offer from an idea with an end and a limit", async () => {
    render(<PlansPage basePath="/adm" />);
    fireEvent.click(await screen.findByText("One free CV"));
    fireEvent.click(screen.getByText("Start the offer"));
    await waitFor(() => expect(h.adminApi.createPromo).toHaveBeenCalled());
    const body = h.adminApi.createPromo.mock.calls[0][1];
    expect(body).toMatchObject({ kind: "pack", amount: 1, code: null, max_people: 100 });
    expect(Date.parse(body.ends_at)).toBeGreaterThan(Date.now());
  });
});

describe("free tier", () => {
  for (const field of ["Credits per day", "Credits per month"])
    it.each(["", "0"])(`does not save ${field} set to "%s"`, async (value) => {
      render(<PlansPage basePath="/adm" />);
      fireEvent.click(await screen.findByText("Edit"));
      const input = screen.getByLabelText(field) as HTMLInputElement;
      fireEvent.change(input, { target: { value } });
      fireEvent.submit(input.form!);
      await waitFor(() => expect(h.toast.error).toHaveBeenCalled());
      expect(h.adminApi.setCreditSettings).not.toHaveBeenCalled();
    });

  it("saves real values and keeps the margin", async () => {
    render(<PlansPage basePath="/adm" />);
    fireEvent.click(await screen.findByText("Edit"));
    fireEvent.change(screen.getByLabelText("Credits per day"), { target: { value: "500" } });
    fireEvent.click(screen.getByText("Save"));
    await waitFor(() =>
      expect(h.adminApi.setCreditSettings).toHaveBeenCalledWith("/adm", {
        margin_pct: 30,
        credit_value_usd: 0.0005,
        free_daily_credits: 500,
        free_monthly_credits: 1000,
      }),
    );
  });
});
