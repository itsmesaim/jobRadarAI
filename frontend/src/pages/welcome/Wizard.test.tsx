// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Market } from "../../types";
import { DEFAULT_PREFS } from "../../utils/defaultPrefs";

const h = vi.hoisted(() => ({
  userApi: { getPreferences: vi.fn(), updatePreferences: vi.fn() },
  cvApi: { get: vi.fn(), upload: vi.fn() },
}));
vi.mock("../../api/index", () => h);
vi.mock("../../components/LimitContactModal", () => ({
  LimitContactModal: () => null,
  parseLimitKindFromDetail: () => null,
}));
vi.mock("react-hot-toast", () => ({
  default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }),
}));

import { Wizard } from "./Wizard";

const card = (country: string, over: Partial<Market> = {}): Market => ({
  country,
  cities: [],
  active: true,
  sponsorship: "",
  visa_type: "",
  salary_amount: null,
  salary_currency: "",
  salary_period: "",
  ...over,
});
const server = (over = {}) => ({
  ...DEFAULT_PREFS,
  primary_role: "",
  experience_level: "mid",
  nationality: "",
  markets: [],
  ...over,
});
const mount = () => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={["/welcome"]}>
        <Routes>
          <Route path="/welcome" element={<Wizard />} />
          <Route path="/" element={<p>Dashboard home</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
};
const next = () => fireEvent.click(screen.getByRole("button", { name: /^(Next|Finish)$/ }));

beforeEach(() => {
  vi.clearAllMocks();
  h.userApi.updatePreferences.mockResolvedValue({});
  h.cvApi.get.mockResolvedValue({ filename: "cv.pdf" });
});
afterEach(cleanup);

describe("first-time wizard", () => {
  it("someone already ready never sees it", async () => {
    h.userApi.getPreferences.mockResolvedValue(
      server({
        primary_role: "Dev",
        nationality: "Irish",
        markets: [card("Ireland", { sponsorship: "needed" })],
      }),
    );
    mount();
    expect(await screen.findByText("Dashboard home")).toBeTruthy();
  });

  it("starts at the first thing missing and cannot go on without it", async () => {
    h.cvApi.get.mockRejectedValue(Object.assign(new Error("no cv"), { response: { status: 404 } }));
    h.userApi.getPreferences.mockResolvedValue(server());
    mount();
    expect(await screen.findByRole("heading", { name: "Upload your CV" })).toBeTruthy();
    expect(screen.getByText("Step 1 of 4")).toBeTruthy();
    next();
    expect((await screen.findByRole("alert")).textContent).toMatch(/Upload your CV/);
    expect(h.userApi.updatePreferences).not.toHaveBeenCalled();
  });

  it("role step saves only the role and level, then moves on", async () => {
    const s = server({ about_me: "keep" });
    h.userApi.getPreferences.mockResolvedValue(s);
    mount();
    fireEvent.change(await screen.findByPlaceholderText(/Backend Developer/), {
      target: { value: "Data Engineer" },
    });
    fireEvent.click(screen.getByRole("radio", { name: /Senior/ }));
    expect(h.userApi.updatePreferences).not.toHaveBeenCalled();
    next();
    await waitFor(() =>
      expect(h.userApi.updatePreferences).toHaveBeenCalledWith({
        ...s,
        primary_role: "Data Engineer",
        experience_level: "senior",
      }),
    );
    expect(await screen.findByRole("heading", { name: "Where you want to work" })).toBeTruthy();
    expect(screen.getByText("Step 3 of 4")).toBeTruthy();
  });

  it("an empty role is refused with a reason, nothing saved", async () => {
    h.userApi.getPreferences.mockResolvedValue(server());
    mount();
    await screen.findByPlaceholderText(/Backend Developer/);
    next();
    expect((await screen.findByRole("alert")).textContent).toMatch(/role/);
    expect(h.userApi.updatePreferences).not.toHaveBeenCalled();
  });

  it("countries: every added country must be answered; Remote is not asked", async () => {
    h.userApi.getPreferences.mockResolvedValue(
      server({ primary_role: "Dev", markets: [card("Germany")] }),
    );
    mount();
    expect(await screen.findByRole("heading", { name: "Where you want to work" })).toBeTruthy();
    next();
    expect((await screen.findByRole("alert")).textContent).toBe("Say if you can work in Germany.");
    fireEvent.click(screen.getByLabelText(/I need sponsorship/));
    fireEvent.change(screen.getByLabelText("Country to add"), { target: { value: "Remote" } });
    fireEvent.click(screen.getByRole("button", { name: "Add country" }));
    expect(screen.queryByRole("radiogroup", { name: /Remote/ })).toBeNull();
    next();
    await waitFor(() => expect(h.userApi.updatePreferences).toHaveBeenCalledTimes(1));
    expect(
      h.userApi.updatePreferences.mock.calls[0][0].markets.map((m: Market) => [
        m.country,
        m.sponsorship,
      ]),
    ).toEqual([
      ["Germany", "needed"],
      ["Remote", ""],
    ]);
    expect(await screen.findByRole("heading", { name: "Your nationality" })).toBeTruthy();
  });

  it("finishing saves the nationality, shows the done screen, and Find jobs goes home", async () => {
    h.userApi.getPreferences.mockResolvedValue(
      server({ primary_role: "Dev", markets: [card("Ireland", { sponsorship: "needed" })] }),
    );
    mount();
    expect(await screen.findByRole("heading", { name: "Your nationality" })).toBeTruthy();
    fireEvent.change(screen.getByPlaceholderText(/Indian/), { target: { value: "Irish" } });
    next();
    await waitFor(() =>
      expect(h.userApi.updatePreferences).toHaveBeenCalledWith(
        expect.objectContaining({ nationality: "Irish" }),
      ),
    );
    expect(await screen.findByRole("heading", { name: "You are set" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Find jobs" }));
    expect(await screen.findByText("Dashboard home")).toBeTruthy();
  });

  it("Back returns to the earlier step without saving", async () => {
    h.userApi.getPreferences.mockResolvedValue(
      server({ primary_role: "Dev", markets: [card("Ireland", { sponsorship: "needed" })] }),
    );
    mount();
    await screen.findByRole("heading", { name: "Your nationality" });
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(await screen.findByRole("heading", { name: "Where you want to work" })).toBeTruthy();
    expect(h.userApi.updatePreferences).not.toHaveBeenCalled();
  });
});
