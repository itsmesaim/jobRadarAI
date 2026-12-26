// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { TOUR_STEPS } from "../utils/tour";

// Every API call answers with something harmless, except the few the page shapes depend on.
vi.mock("../api/index", async () => {
  const { DEFAULT_PREFS } = await import("../utils/defaultPrefs");
  const prefs = {
    ...DEFAULT_PREFS,
    primary_role: "Dev",
    markets: [
      {
        country: "Ireland",
        cities: [],
        active: true,
        sponsorship: "needed",
        visa_type: "",
        salary_amount: null,
        salary_currency: "",
        salary_period: "",
      },
    ],
  };
  const answers: Record<string, unknown> = {
    getPreferences: prefs,
    get: {
      filename: "cv.pdf",
      structured: { skills: [], projects: [{ name: "Alpha" }], experience: [] },
    },
    getSkillOverrides: { overrides: [] },
    getAiModels: { models: [] },
    status: {},
    getMarketing: false,
    getDataSummary: undefined,
  };
  const api = (name: string) =>
    new Proxy(
      {},
      {
        get: (_t, method: string) => async () => (method in answers ? answers[method] : {}),
        has: () => true,
        ownKeys: () => [],
      },
    ) as Record<string, () => Promise<unknown>> & { _: string };
  return {
    cvApi: api("cv"),
    userApi: api("user"),
    authApi: api("auth"),
    crawlerApi: api("crawler"),
    supportApi: api("support"),
    jobsApi: api("jobs"),
    hasCv: () => true,
  };
});
vi.mock("../components/MfaSetup", () => ({ MfaCard: () => <p>mfa</p> }));
vi.mock("../components/SupportForm", () => ({ SupportForm: () => <p>support</p> }));
vi.mock("../components/Modal", () => ({ Overlay: () => null }));
vi.mock("react-hot-toast", () => ({
  default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }),
}));

import { SettingsPage } from "./Settings";

const mount = (url: string) => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[url]}>
        <Routes>
          <Route path="/settings" element={<SettingsPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
};

beforeEach(() => vi.clearAllMocks());
afterEach(cleanup);

describe("Settings page", () => {
  it("opens the section named by ?section=", async () => {
    mount("/settings?section=notifications");
    expect(await screen.findByRole("heading", { name: "Notifications", level: 2 })).toBeTruthy();
  });

  it.each([
    ["you", "Profile"],
    ["search", "Job search"],
    ["ai", "AI and credits"],
    ["help", "Account"],
    ["data", "Account"],
  ])("an old ?group=%s link still lands on %s", async (group, heading) => {
    mount(`/settings?group=${group}`);
    expect(await screen.findByRole("heading", { name: heading, level: 2 })).toBeTruthy();
  });
});

describe("setup tour targets exist where the tour sends people", () => {
  it.each(TOUR_STEPS.map((s) => [s.target, s.group] as const))(
    "%s is on the %s section",
    async (target, group) => {
      const { container } = mount(`/settings?section=${group}`);
      await waitFor(() =>
        expect(container.querySelector(`[data-tour="${target}"]`)).not.toBeNull(),
      );
    },
  );
});
