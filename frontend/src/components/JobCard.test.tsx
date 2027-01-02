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

const card = (status: string, extra: object = {}, variant: "row" | undefined = "row") => (
  <QueryClientProvider client={new QueryClient()}>
    <MemoryRouter>
      <JobCard
        variant={variant}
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
            ...extra,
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

it.each(["row", undefined] as const)("says when a score used the old CV (%s)", (variant) => {
  const { rerender } = render(card("NEW", { score_outdated: true }, variant));
  expect(screen.getByText(/Scored with your old CV/)).toBeTruthy();
  rerender(card("NEW", {}, variant));
  expect(screen.queryByText(/Scored with your old CV/)).toBeNull();
});

it.each(["row", undefined] as const)("shows the work-rights note (%s)", (variant) => {
  render(card("NEW", { work_rights_note: "Check you can work there." }, variant));
  expect(screen.getByText("Check you can work there.")).toBeTruthy();
});
