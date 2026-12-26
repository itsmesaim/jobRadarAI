// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Market } from "../../../types";
import { DEFAULT_PREFS } from "../../../utils/defaultPrefs";

const h = vi.hoisted(() => ({
  userApi: { getPreferences: vi.fn(), updatePreferences: vi.fn() },
  cvApi: { get: vi.fn() },
  ask: vi.fn(),
}));
vi.mock("../../../api/index", () => h);
vi.mock("../../../components/askConfirm", () => ({ askConfirm: h.ask }));
vi.mock("react-hot-toast", () => ({
  default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }),
}));

import { SettingsPreviewPage } from "../../SettingsPreview";
import { CountriesSection, marketSummary } from "./CountriesSection";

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
const server = (markets: Market[], over = {}) => ({
  ...DEFAULT_PREFS,
  primary_role: "Engineer",
  experience_level: "mid",
  nationality: "Indian",
  visa_status: "",
  markets,
  ...over,
});
const mount = (ui: React.ReactElement, path = "/") => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/welcome" element={<p>Setup wizard</p>} />
          <Route path="*" element={ui} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
};
const row = (label: string) =>
  screen.getByText(label, { selector: ".s2-k" }).closest(".s2-row") as HTMLElement;

beforeEach(() => {
  vi.clearAllMocks();
  h.userApi.updatePreferences.mockResolvedValue({});
  h.cvApi.get.mockResolvedValue({ filename: "cv.pdf" });
});
afterEach(cleanup);

describe("country rows", () => {
  it("summary says plainly when the work-rights answer is missing, and Remote is never asked", () => {
    expect(marketSummary(card("Germany"))).toMatch(/Work rights not answered/);
    expect(
      marketSummary(
        card("Ireland", {
          sponsorship: "needed",
          cities: ["Dublin"],
          salary_amount: 60000,
          salary_currency: "EUR",
          salary_period: "year",
        }),
      ),
    ).toBe("Searching · Dublin · Needs sponsorship · 60,000 EUR per year");
    expect(marketSummary(card("Remote"))).not.toMatch(/Work rights/);
  });

  it("one row per country; an unanswered one asks to Answer, with no Save until picked", async () => {
    h.userApi.getPreferences.mockResolvedValue(
      server([card("Ireland", { sponsorship: "needed" }), card("Germany")]),
    );
    mount(<CountriesSection />);
    await screen.findByText("Germany", { selector: ".s2-k" });
    expect(within(row("Ireland")).getByRole("button", { name: "Edit" })).toBeTruthy();
    fireEvent.click(within(row("Germany")).getByRole("button", { name: "Answer" }));
    expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByLabelText(/I need sponsorship/));
    expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(
      false,
    );
    expect(h.userApi.updatePreferences).not.toHaveBeenCalled();
  });

  it("saving one country keeps the other countries from the newest server copy", async () => {
    const stale = server([card("Ireland", { sponsorship: "needed" }), card("Germany")]);
    h.userApi.getPreferences.mockResolvedValueOnce(stale);
    mount(<CountriesSection />);
    await screen.findByText("Germany", { selector: ".s2-k" });
    fireEvent.click(within(row("Germany")).getByRole("button", { name: "Answer" }));
    fireEvent.click(screen.getByLabelText(/I need sponsorship/));
    // meanwhile Ireland was changed elsewhere
    const newer = server([
      card("Ireland", { sponsorship: "not_needed", visa_type: "Stamp 4" }),
      card("Germany"),
    ]);
    h.userApi.getPreferences.mockResolvedValue(newer);
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(h.userApi.updatePreferences).toHaveBeenCalledTimes(1));
    expect(h.userApi.updatePreferences).toHaveBeenCalledWith({
      ...newer,
      markets: [
        card("Ireland", { sponsorship: "not_needed", visa_type: "Stamp 4" }),
        card("Germany", { sponsorship: "needed" }),
      ],
    });
  });

  it("a salary without currency is refused before saving", async () => {
    h.userApi.getPreferences.mockResolvedValue(
      server([card("Ireland", { sponsorship: "needed" })]),
    );
    mount(<CountriesSection />);
    await screen.findByText("Ireland", { selector: ".s2-k" });
    fireEvent.click(within(row("Ireland")).getByRole("button", { name: "Edit" }));
    fireEvent.change(screen.getByLabelText("Ireland salary"), { target: { value: "50000" } });
    expect((await screen.findByRole("alert")).textContent).toMatch(/pick the salary currency/);
    expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("Remove asks first; No keeps the country", async () => {
    h.ask.mockResolvedValue(false);
    h.userApi.getPreferences.mockResolvedValue(
      server([card("Ireland", { sponsorship: "needed" }), card("Germany")]),
    );
    mount(<CountriesSection />);
    await screen.findByText("Germany", { selector: ".s2-k" });
    fireEvent.click(within(row("Germany")).getByRole("button", { name: "Answer" }));
    fireEvent.click(screen.getByRole("button", { name: /Remove Germany/ }));
    await waitFor(() => expect(h.ask).toHaveBeenCalledTimes(1));
    expect(h.userApi.updatePreferences).not.toHaveBeenCalled();
  });

  it("Remove after Yes saves the list without that country", async () => {
    h.ask.mockResolvedValue(true);
    const s = server([card("Ireland", { sponsorship: "needed" }), card("Germany")]);
    h.userApi.getPreferences.mockResolvedValue(s);
    mount(<CountriesSection />);
    await screen.findByText("Germany", { selector: ".s2-k" });
    fireEvent.click(within(row("Germany")).getByRole("button", { name: "Answer" }));
    fireEvent.click(screen.getByRole("button", { name: /Remove Germany/ }));
    await waitFor(() =>
      expect(h.userApi.updatePreferences).toHaveBeenCalledWith({
        ...s,
        markets: [card("Ireland", { sponsorship: "needed" })],
      }),
    );
  });

  it("Add a country adds an unanswered card on Save, and nothing before", async () => {
    const s = server([card("Ireland", { sponsorship: "needed" })]);
    h.userApi.getPreferences.mockResolvedValue(s);
    mount(<CountriesSection />);
    await screen.findByText("Add a country", { selector: ".s2-k" });
    fireEvent.click(within(row("Add a country")).getByRole("button", { name: "Add" }));
    fireEvent.change(screen.getByLabelText("Country to add"), { target: { value: "Germany" } });
    expect(h.userApi.updatePreferences).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(h.userApi.updatePreferences).toHaveBeenCalledTimes(1));
    expect(
      h.userApi.updatePreferences.mock.calls[0][0].markets.map((m: Market) => [
        m.country,
        m.sponsorship,
      ]),
    ).toEqual([
      ["Ireland", "needed"],
      ["Germany", ""],
    ]);
  });

  it("visa notes are optional and sit under Advanced", async () => {
    h.userApi.getPreferences.mockResolvedValue(
      server([card("Ireland", { sponsorship: "needed" })], { visa_status: "Stamp 1G" }),
    );
    mount(<CountriesSection />);
    await screen.findByText("Nationality", { selector: ".s2-k" });
    expect(screen.queryByText("Visa notes", { selector: ".s2-k" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Advanced/ }));
    expect(within(row("Visa notes")).getByText(/Stamp 1G/)).toBeTruthy();
  });
});

describe("Ready chip on the preview", () => {
  it("says how many are left and names the country, then Ready once answered", async () => {
    h.userApi.getPreferences.mockResolvedValue(
      server([card("Ireland", { sponsorship: "needed" }), card("Germany")]),
    );
    mount(<SettingsPreviewPage />, "/settings-preview?section=countries");
    expect(await screen.findByRole("button", { name: "1 left" })).toBeTruthy();
    expect(screen.getByText("Say if you can work in Germany")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "1 left" })); // the chip opens the setup wizard
    expect(await screen.findByText("Setup wizard")).toBeTruthy();
    cleanup();
    h.userApi.getPreferences.mockResolvedValue(
      server([
        card("Ireland", { sponsorship: "needed" }),
        card("Germany", { sponsorship: "needed" }),
      ]),
    );
    mount(<SettingsPreviewPage />, "/settings-preview?section=countries");
    expect(await screen.findByText("Ready")).toBeTruthy();
  });
});
