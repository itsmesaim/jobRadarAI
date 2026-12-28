// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Job } from "../types";

const h = vi.hoisted(() => ({ jobsApi: { pasteDescription: vi.fn().mockResolvedValue({}) } }));
vi.mock("../api", () => h);
vi.mock("react-hot-toast", () => ({ default: { success: vi.fn(), error: vi.fn() } }));

import { ShortPreview } from "./ShortPreview";

afterEach(cleanup);

const mount = (url: string) =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ShortPreview job={{ id: "j1", url } as Job} />
    </QueryClientProvider>,
  );

describe("ShortPreview", () => {
  it("links the listing and saves a pasted description", async () => {
    mount("https://example.com/job");
    expect(screen.getByText("Short preview only.")).toBeTruthy();
    expect(screen.getByText("Original listing").getAttribute("href")).toBe(
      "https://example.com/job",
    );
    fireEvent.click(screen.getByText("Paste the full description"));
    fireEvent.change(screen.getByLabelText("Full job description"), {
      target: { value: "the whole thing" },
    });
    fireEvent.click(screen.getByText("Save description"));
    await waitFor(() =>
      expect(h.jobsApi.pasteDescription).toHaveBeenCalledWith("j1", "the whole thing"),
    );
  });

  it("does not link a script URL", () => {
    mount("javascript:alert(1)");
    expect(screen.queryByText("Original listing")).toBeNull();
  });
});
