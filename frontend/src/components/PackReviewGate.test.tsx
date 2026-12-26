// @vitest-environment jsdom
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  getPackReview: vi.fn(),
  markPackReviewSeen: vi.fn(),
}));
vi.mock("../api", () => ({ jobsApi: api }));

import { usePackReview } from "./PackReview";

const download = { cv: vi.fn(), cover: vi.fn() };
let gate: (k: "cv" | "cover") => Promise<void>;
let modal: React.ReactNode;

function Harness() {
  const r = usePackReview("j1", download);
  gate = r.gate;
  modal = r.reviewModal;
  return <>{r.reviewModal}</>;
}

beforeEach(() => {
  vi.clearAllMocks();
  api.markPackReviewSeen.mockResolvedValue(undefined);
});
afterEach(cleanup);

describe("download gate", () => {
  it("opens the review when lines are pending and it was not seen", async () => {
    api.getPackReview.mockResolvedValue({ pending: 2, seen: false, items: [] });
    render(<Harness />);
    await act(() => gate("cv"));
    expect(download.cv).not.toHaveBeenCalled();
    expect(modal).not.toBeNull();
  });

  it("downloads straight away once the review was seen, with lines still pending", async () => {
    api.getPackReview.mockResolvedValue({ pending: 2, seen: true, items: [] });
    render(<Harness />);
    await act(() => gate("cover"));
    expect(download.cover).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("downloads straight away when nothing is pending", async () => {
    api.getPackReview.mockResolvedValue({ pending: 0, seen: false, items: [] });
    render(<Harness />);
    await act(() => gate("cv"));
    expect(download.cv).toHaveBeenCalledTimes(1);
  });

  it("marks the review as seen when the user downloads from it", async () => {
    api.getPackReview.mockResolvedValue({
      pending: 1,
      seen: false,
      items: [],
      letter_words: 100,
      has_opening: true,
    });
    render(<Harness />);
    await act(() => gate("cv")); // opens the review
    const button = await screen.findByRole("button", { name: /Download CV anyway/ });
    await act(async () => button.click());
    await waitFor(() => expect(download.cv).toHaveBeenCalledTimes(1));
    expect(api.markPackReviewSeen).toHaveBeenCalledWith("j1");
  });

  it("still downloads when marking it seen fails", async () => {
    api.getPackReview.mockResolvedValue({
      pending: 1,
      seen: false,
      items: [],
      letter_words: 100,
      has_opening: true,
    });
    api.markPackReviewSeen.mockRejectedValue(new Error("offline"));
    render(<Harness />);
    await act(() => gate("cover"));
    const button = await screen.findByRole("button", { name: /Download cover letter anyway/ });
    await act(async () => button.click());
    await waitFor(() => expect(download.cover).toHaveBeenCalledTimes(1));
  });
});
