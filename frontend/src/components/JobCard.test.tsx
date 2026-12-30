// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({ updateStatus: vi.fn() }));
vi.mock("../api/index", () => ({ jobsApi: h }));
vi.mock("react-hot-toast", () => ({
  default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }),
}));

import toast from "react-hot-toast";
import { JobCard } from "./JobCard";

const card = (status: string) => (
  <QueryClientProvider client={new QueryClient()}>
    <MemoryRouter>
      <JobCard
        variant="row"
        job={
          {
            id: "j1",
            title: "Data Engineer",
            company: "Acme",
            source: "lever",
            score: 8,
            matched_strengths: [],
            gaps: [],
            status,
          } as never
        }
        onStatusChange={() => {}}
        onHidden={() => {}}
      />
    </MemoryRouter>
  </QueryClientProvider>
);
const save = () =>
  screen.getByRole("button", { name: /^(Save|Unsave) Data Engineer$/ }) as HTMLButtonElement;

beforeEach(() => vi.clearAllMocks());
afterEach(cleanup);

it("follows the server when the job was saved in another tab", () => {
  const { rerender } = render(card("NEW"));
  expect(save().textContent).toMatch(/^\s*Save$/);
  rerender(card("SAVED"));
  expect(save().textContent).toMatch(/Saved/);
});

it("a double click saves once and says so once", async () => {
  let done!: (v: object) => void;
  h.updateStatus.mockReturnValue(new Promise((r) => (done = r)));
  render(card("NEW"));
  fireEvent.click(save());
  fireEvent.click(save());
  expect(h.updateStatus).toHaveBeenCalledTimes(1);
  expect(save().disabled).toBe(true);
  done({});
  await waitFor(() => expect(save().disabled).toBe(false));
  expect(toast.success).toHaveBeenCalledTimes(1);
});
