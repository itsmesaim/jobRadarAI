// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({ list: vi.fn() }));
vi.mock("../api/index", () => {
  const api = (answers: Record<string, unknown>) =>
    new Proxy(answers, {
      get: (t, m: string) => (m in t ? t[m] : async () => ({})),
      has: () => true,
    });
  return {
    jobsApi: api({ list: h.list }),
    cvApi: api({}),
    userApi: api({}),
    authApi: api({}),
    crawlerApi: api({}),
    supportApi: api({}),
    hasCv: () => true,
  };
});
vi.mock("react-hot-toast", () => ({
  default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }),
}));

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
  useAuthStore.setState({ user: { id: "u1", name: "Riley" } });
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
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
