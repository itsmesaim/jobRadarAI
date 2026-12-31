// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({
  list: vi.fn(),
  search: vi.fn(),
  status: vi.fn(),
  prefs: vi.fn(),
  cv: vi.fn(),
  unhide: vi.fn(),
  rateAll: vi.fn(),
}));
const unfaked = vi.hoisted(() => [] as string[]);
vi.mock("../api/index", () => {
  const api = (answers: Record<string, unknown>) =>
    new Proxy(answers, {
      get: (t, m: string) =>
        m in t
          ? t[m]
          : async () => {
              unfaked.push(m); // pages catch errors, so the test is failed after it ends
              throw new Error(`the test does not fake ${m}()`);
            },
      has: () => true,
    });
  return {
    jobsApi: api({
      list: h.list,
      unhide: h.unhide,
      rateAll: h.rateAll,
      markOldSeen: async () => {},
    }),
    cvApi: api({ get: () => h.cv() }),
    // Never answers, so the "finish setup first" gate stays out of the way.
    userApi: api({ getPreferences: () => h.prefs() }),
    authApi: api({}),
    crawlerApi: api({ search: h.search, status: h.status }),
    supportApi: api({}),
    hasCv: () => true,
  };
});
vi.mock("react-hot-toast", () => ({
  default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }),
}));

import toast from "react-hot-toast";
import { DEFAULT_PREFS } from "../utils/defaultPrefs";
import { useAuthStore } from "../hooks/useStores";
import { Dashboard } from "./Dashboard";

const job = (over: object) => ({
  id: "j1",
  title: "Data Engineer",
  company: "Acme",
  location: "Dublin",
  status: "NEW",
  source: "jooble",
  score: null,
  matched_strengths: [],
  gaps: [],
  verdict: "Not rated yet",
  rating_in_progress: false,
  ...over,
});
const page = (jobs: object[]) => ({ jobs, total: jobs.length, pages: 1, account_total: 1 });
const listCalls = () => h.list.mock.calls.filter(([p]) => p.limit === 20);
const tick = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

const client = () =>
  new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 30_000 } } });
const mount = (qc = client()) =>
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <Dashboard />
      </MemoryRouter>
    </QueryClientProvider>,
  );

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  h.list.mockReset();
  h.search.mockReset();
  h.prefs.mockReset().mockReturnValue(new Promise(() => {}));
  h.cv.mockReset().mockResolvedValue({});
  h.status.mockReset().mockResolvedValue({});
  vi.mocked(toast).mockClear();
  vi.mocked(toast.success).mockClear();
  vi.mocked(toast.error).mockClear();
  useAuthStore.setState({ user: { id: "u1", name: "Riley" } });
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  expect(unfaked.splice(0)).toEqual([]);
});

describe("Dashboard job list", () => {
  it.each([
    ["the account is still loading", null],
    ["the jobs are still loading", { id: "u1" }],
  ])("never says there are no jobs while %s", async (_name, user) => {
    useAuthStore.setState({ user });
    h.list.mockReturnValue(new Promise(() => {}));
    mount();
    await tick(50);
    expect(screen.queryByText("No jobs yet")).toBeNull();
    expect(screen.queryByText(/\b0 jobs\b/)).toBeNull();
    expect(screen.getByLabelText("Loading your jobs")).toBeTruthy();
  });

  it("says loading failed instead of saying there are no jobs", async () => {
    h.list.mockRejectedValue(new Error("down"));
    mount();
    expect(await screen.findByRole("button", { name: "Try again" })).toBeTruthy();
    expect(screen.queryByText("No jobs yet")).toBeNull();
  });

  it("picks up the score of a job that was being scored", async () => {
    h.list.mockResolvedValue(page([job({ rating_in_progress: true })]));
    mount();
    await screen.findAllByText(/Scoring/);
    h.list.mockResolvedValue(page([job({ score: 8, verdict: "Good fit" })]));
    await tick(5000);
    expect(screen.queryByText("Scoring...")).toBeNull();
  });

  it("asks again when you come back to the list", async () => {
    h.list.mockResolvedValue(page([job({})]));
    const qc = client();
    mount(qc).unmount();
    await tick(50);
    const before = listCalls().length;
    mount(qc);
    await tick(50);
    expect(listCalls().length).toBeGreaterThan(before);
  });

  it("shows at once that it is searching, and asks the server for all matches", async () => {
    h.list.mockResolvedValue(page([job({})]));
    mount();
    await screen.findByText("Data Engineer");
    fireEvent.change(screen.getByLabelText(/Search your jobs/), { target: { value: "python" } });
    expect(screen.getByText("Searching your jobs...")).toBeTruthy();
    await tick(500);
    expect(listCalls()[listCalls().length - 1][0].q).toBe("python");
    await waitFor(() => expect(screen.queryByText("Searching your jobs...")).toBeNull());
  });
});

describe("Dashboard search for new jobs", () => {
  const result = (over: object) => ({ found: 2246, stored: 0, new_old: 0, warning: null, ...over });

  const search = async () => {
    h.list.mockResolvedValue(page([job({})]));
    mount();
    await screen.findByText("Data Engineer");
    fireEvent.click(screen.getAllByRole("button", { name: "Look for new jobs" })[0]);
    await tick(100);
  };
  const ready = () => {
    expect(h.search).toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: /Searching/ })).toBeNull();
    const button = screen.getAllByRole("button", { name: "Look for new jobs" })[0];
    expect((button as HTMLButtonElement).disabled).toBe(false);
  };

  it.each([
    [{}, "Checked 2,246 openings, no new matches"],
    [{ found: 1 }, "Checked 1 opening, no new matches"],
    [{ stored: 5 }, "Added 5 new jobs (checked 2,246 openings)"],
    [{ found: 1, stored: 1 }, "Added 1 new job (checked 1 opening)"],
    [
      { stored: 5, new_old: 2 },
      "Added 5 new jobs (checked 2,246 openings) (2 already old, see Old jobs)",
    ],
  ])("says what a search did: %o", async (over, message) => {
    h.search.mockResolvedValue(result(over));
    await search();
    expect(toast.success).toHaveBeenCalledWith(message);
    ready();
  });

  it.each([
    [0, "JSearch is at its limit."],
    [1, "1 new job added. JSearch is at its limit."],
    [2, "2 new jobs added. JSearch is at its limit."],
  ])("keeps the source warning with %i new", async (stored, message) => {
    h.search.mockResolvedValue(result({ stored, warning: "JSearch is at its limit." }));
    await search();
    expect(toast).toHaveBeenCalledWith(message, expect.anything());
    ready();
  });

  it("frees the button when there are no credits left to score", async () => {
    h.search.mockResolvedValue(result({ stored: 2 }));
    // Credits are there when the button is pressed, gone when the search comes back.
    h.status.mockResolvedValue({ rating_limit: 1, ratings_used: 1 }).mockResolvedValueOnce({});
    await search();
    expect(toast.error).toHaveBeenCalled();
    ready();
  });

  it.each(["Search failed", "Search limit reached."])(
    "frees the button after the error %s",
    async (detail) => {
      h.search.mockRejectedValue({ response: { data: { detail } } });
      await search();
      expect(toast.error).toHaveBeenCalled();
      ready();
    },
  );
});

describe("a new account on a phone", () => {
  it("goes to the page with the upload button, not the settings menu", async () => {
    h.list.mockResolvedValue(page([]));
    h.prefs.mockResolvedValue({ ...DEFAULT_PREFS });
    h.cv.mockResolvedValue(null);
    let at = "";
    const Where = () => {
      const l = useLocation();
      at = l.pathname + l.search;
      return null;
    };
    render(
      <QueryClientProvider client={client()}>
        <MemoryRouter>
          <Dashboard />
          <Where />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "Upload your CV" }));
    expect(at).toBe("/settings?section=profile");
  });
});

describe("jobs hidden by filters", () => {
  const open = async () => {
    fireEvent.click(await screen.findByRole("button", { name: /^Filters/ }));
    fireEvent.click(screen.getByRole("button", { name: "Hidden by filters (1)" }));
  };

  it("lists them and brings one back", async () => {
    h.list.mockImplementation(async (p: { age?: string }) => ({
      ...page([job({ title: p.age === "filtered" ? "Senior Engineer" : "Data Engineer" })]),
      filtered_total: 1,
    }));
    h.unhide.mockReset().mockResolvedValue(undefined);
    mount();
    await open();
    expect(await screen.findByText("Senior Engineer")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Not for me" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Show anyway Senior Engineer" }));
    await waitFor(() => expect(h.unhide).toHaveBeenCalledWith("j1"));
  });

  it("updates the count of jobs to score after Show anyway", async () => {
    h.list.mockResolvedValue({ ...page([job({ title: "Senior Engineer" })]), filtered_total: 1 });
    h.unhide.mockReset().mockResolvedValue(undefined);
    mount();
    await open();
    await screen.findByText("Senior Engineer");
    const before = h.status.mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: "Show anyway Senior Engineer" }));
    await waitFor(() => expect(h.status.mock.calls.length).toBeGreaterThan(before));
  });

  it("says one job matches, not match", async () => {
    h.list.mockResolvedValue({
      ...page([job({ title: "Senior Engineer" })]),
      total: 1,
      filtered_total: 1,
    });
    mount();
    await open();
    expect(await screen.findByText(/1 job matches your filters/)).toBeTruthy();
  });

  it("marks a job that asks for more years", async () => {
    h.list.mockResolvedValue(page([job({ years_asked: 5 })]));
    mount();
    expect(await screen.findByText("Asks for 5+ years")).toBeTruthy();
  });
});

describe("after a search", () => {
  const search = async (autoScore: boolean, credits: object = {}) => {
    h.prefs.mockResolvedValue({
      ...DEFAULT_PREFS,
      primary_role: "Developer",
      experience_level: "junior",
      nationality: "Irish",
      markets: [{ country: "Ireland", active: true, sponsorship: "not_needed", cities: [] }],
      auto_score: autoScore,
    });
    h.list.mockResolvedValue(page([job({})]));
    h.search.mockResolvedValue({ found: 9, stored: 4, new_old: 2, new_hidden: 1 });
    h.rateAll.mockReset().mockResolvedValue({ will_rate_up_to: 0 });
    h.status.mockResolvedValue({ rating_limit: 10, ratings_used: 0, ...credits });
    mount();
    await screen.findByText("Data Engineer");
    fireEvent.click(screen.getByRole("button", { name: "Look for new jobs" }));
    await waitFor(() => expect(toast.success).toHaveBeenCalled());
    await tick(50);
  };

  it("says how many of the new jobs are old or hidden", async () => {
    await search(true);
    expect(toast.success).toHaveBeenCalledWith(
      "Added 4 new jobs (checked 9 openings) (2 already old, see Old jobs)" +
        " (1 above your level, see Hidden by filters)",
    );
    expect(h.rateAll).toHaveBeenCalled();
  });

  it("scores with bought credits after the daily allowance is used up", async () => {
    const spent = {
      daily_token_limit: 1000,
      daily_tokens_used: 1000,
      daily_tokens_remaining: 0,
      topup_credits_remaining: 500,
    };
    await search(true, spent);
    expect(h.rateAll).toHaveBeenCalled();
    expect(toast.error).not.toHaveBeenCalled();
  });

  it("scores nothing when auto-scoring is off", async () => {
    await search(false);
    expect(h.rateAll).not.toHaveBeenCalled();
  });
});

describe("what the dashboard says about scoring", () => {
  const lead = async (scoring: object | null, autoScore = true) => {
    h.prefs.mockResolvedValue({ ...DEFAULT_PREFS, auto_score: autoScore });
    // limit 1 is the "next step" query: with no strong match the lead is about scoring.
    h.list.mockImplementation(async (p: { limit: number }) => page(p.limit === 1 ? [] : [job({})]));
    h.status.mockResolvedValue({ unrated_count: 4, last_search_scoring: scoring });
    mount();
    await screen.findByRole("heading", { name: "Score your 4 new jobs" });
  };

  it.each([
    [{ scored: 3, failed: false }, true, "We scored 3 jobs from your last search."],
    [{ scored: 1, failed: false }, true, "We scored 1 job from your last search."],
    [{ scored: 0, failed: true }, true, "Scoring did not work after your last search."],
    [{ scored: 0, failed: false }, true, "These jobs have not been scored yet."],
    [null, true, "These jobs have not been scored yet."],
    [{ scored: 3, failed: false }, false, "Auto-scoring is off."],
  ])("after %j with auto-scoring %s", async (scoring, autoScore, text) => {
    await lead(scoring, autoScore);
    expect(await screen.findByText(new RegExp(text))).toBeTruthy();
    if (!text.startsWith("We scored")) expect(screen.queryByText(/We scored/)).toBeNull();
  });
});

describe("before the answers arrive", () => {
  it("does not say there are no matches while loading", async () => {
    h.list.mockReturnValue(new Promise(() => {}));
    h.status.mockReturnValue(new Promise(() => {}));
    mount();
    await tick(50);
    expect(screen.queryByText("No strong matches are waiting right now.")).toBeNull();
    expect(screen.getByRole("heading", { name: "Loading..." })).toBeTruthy();
  });
});
