// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Job } from "../types";

vi.mock("../api/index", () => ({ jobsApi: {}, userApi: {}, cvApi: {}, hasCv: () => true }));

import { JobCard } from "./JobCard";
import { ScoreBadge } from "./ScoreBadge";

afterEach(cleanup);

const job = {
  id: "j1",
  title: "Developer",
  company: "Acme",
  score: null,
  insufficient_info: true,
  status: "NEW",
  source: "jooble",
  matched_strengths: [],
  gaps: [],
  verdict: "Not enough information to judge.",
} as unknown as Job;

describe("a job with not enough information", () => {
  it("says so on the list row, not 'New' or a score", () => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <JobCard job={job} variant="row" />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(screen.getByRole("img", { name: "Not enough information to score" })).toBeTruthy();
    expect(screen.queryByText("New")).toBeNull();
    expect(screen.queryByText("Not scored yet.")).toBeNull();
  });

  it("says so on the badge", () => {
    render(<ScoreBadge score={null} insufficient />);
    expect(screen.getByText("Not enough info")).toBeTruthy();
  });
});
