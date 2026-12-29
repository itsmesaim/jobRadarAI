// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { Toaster, toast } from "react-hot-toast";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({ hide: vi.fn(), unhide: vi.fn() }));
vi.mock("../api/index", () => ({ jobsApi: h }));

import { JobCard } from "./JobCard";

const job = {
  id: "j1",
  title: "Data Engineer",
  company: "Acme",
  status: "NEW",
  source: "greenhouse",
  score: 8,
  matched_strengths: [],
  gaps: [],
  verdict: "Good fit.",
};
const onHidden = vi.fn();
const open = (over: object = {}) => {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <JobCard
          variant="row"
          job={{ ...job, ...over } as never}
          onStatusChange={() => {}}
          onHidden={onHidden}
        />
        <Toaster />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  fireEvent.click(screen.getByRole("button", { name: "Not for me" }));
};
const gone = () => expect(screen.queryByText("Why hide this one?")).toBeNull();

beforeEach(() => {
  vi.clearAllMocks();
  window.matchMedia = () =>
    ({ matches: false, addEventListener() {}, removeEventListener() {} }) as never;
  h.hide.mockResolvedValue({});
  h.unhide.mockResolvedValue({});
});
afterEach(() => {
  toast.remove();
  cleanup();
});

describe("Not for me", () => {
  it.each([
    ["a click outside", () => fireEvent.click(screen.getByRole("dialog"))],
    ["Escape", () => fireEvent.keyDown(document, { key: "Escape" })],
    ["Cancel", () => fireEvent.click(screen.getByRole("button", { name: "Cancel" }))],
  ])("%s keeps the job", (_, cancel) => {
    open();
    cancel();
    gone();
    expect(h.hide).not.toHaveBeenCalled();
  });

  it("can be undone", async () => {
    open();
    fireEvent.click(screen.getByRole("button", { name: "Wrong location" }));
    await waitFor(() => expect(h.hide).toHaveBeenCalledWith("j1", "location"));
    fireEvent.click(await screen.findByRole("button", { name: "Undo" }));
    await waitFor(() => expect(h.unhide).toHaveBeenCalledWith("j1"));
    await waitFor(() => expect(onHidden).toHaveBeenCalledTimes(2)); // the list reloads
  });

  it("hides a job added by hand like any other, with Undo", async () => {
    open({ source: "manual" });
    expect(screen.queryByText(/cannot be undone/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Just hide it" }));
    fireEvent.click(await screen.findByRole("button", { name: "Undo" }));
    await waitFor(() => expect(h.unhide).toHaveBeenCalledWith("j1"));
  });
});
