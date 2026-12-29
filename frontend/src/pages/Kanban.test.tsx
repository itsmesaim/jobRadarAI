// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({ list: vi.fn(), rateAllSaved: vi.fn(), rerateQuote: vi.fn() }));
vi.mock("../api/index", () => ({ jobsApi: h }));
vi.mock("react-hot-toast", () => ({
  default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }),
}));

import { useAuthStore } from "../hooks/useStores";
import { KanbanPage } from "./Kanban";

const job = { id: "j1", title: "Data Engineer", company: "Acme", status: "SAVED", score: 8 };
const mount = () =>
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <MemoryRouter>
        <KanbanPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );

beforeEach(() => {
  vi.clearAllMocks();
  window.matchMedia = () =>
    ({ matches: false, addEventListener() {}, removeEventListener() {} }) as never;
  useAuthStore.setState({ user: { id: "u1", name: "Riley" } as never });
});
afterEach(cleanup);

describe("when the board cannot be loaded", () => {
  it("says so, never that there are no jobs, and tries again", async () => {
    h.list.mockRejectedValueOnce(new Error("500")).mockResolvedValue({ jobs: [job] });
    mount();
    expect(await screen.findByText(/Could not load your board/)).toBeTruthy();
    expect(screen.queryByText(/No jobs on your board/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Acme")).toBeTruthy();
  });
});

describe("Score these jobs again", () => {
  const press = async () => {
    h.list.mockResolvedValue({ jobs: [job] });
    h.rerateQuote.mockResolvedValue({ jobs: 24, credits: 96 });
    h.rateAllSaved.mockResolvedValue({ message: "Started" });
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Score these jobs again" }));
    await screen.findByText("Score 24 jobs again?");
    expect(screen.getByText(/About 96 credits/)).toBeTruthy();
    expect(h.rateAllSaved).not.toHaveBeenCalled();
  };

  it("asks with the price first, and Cancel spends nothing", async () => {
    await press();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByText("Score 24 jobs again?")).toBeNull());
    expect(h.rateAllSaved).not.toHaveBeenCalled();
  });

  it("starts after a yes", async () => {
    await press();
    fireEvent.click(screen.getByRole("button", { name: "Score them" }));
    await waitFor(() => expect(h.rateAllSaved).toHaveBeenCalledTimes(1));
  });
});
