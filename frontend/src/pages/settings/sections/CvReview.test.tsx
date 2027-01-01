// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({ get: vi.fn(), reviewed: vi.fn(), upload: vi.fn() }));
vi.mock("../../../api/index", () => ({ cvApi: h, userApi: {}, jobsApi: {} }));
vi.mock("react-hot-toast", () => ({
  default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }),
}));

import { CvRow } from "./ProfileSection";

afterEach(cleanup);

const WARNING = 'Employer "Google" is not in the text of your CV.';
const cv = (parse_warnings?: string[]) => ({
  filename: "cv.pdf",
  structured: { skills: [], experience: [], projects: [], parse_warnings },
});

describe("CV review list", () => {
  it("names the sections that have no field of their own", async () => {
    const more = cv();
    h.get.mockResolvedValue({
      ...more,
      structured: {
        ...more.structured,
        other_sections: [
          { title: "Publications", items: ["Graphs at scale"] },
          { title: "Awards", items: ["Best Newcomer"] },
        ],
      },
    });
    render(
      <QueryClientProvider client={new QueryClient()}>
        <CvRow />
      </QueryClientProvider>,
    );
    expect(await screen.findByText(/Publications, Awards/)).toBeTruthy();
  });

  it("stays on the page until the user says they checked it", async () => {
    h.get.mockResolvedValue(cv([WARNING]));
    h.reviewed.mockImplementation(async () => h.get.mockResolvedValue(cv()));
    render(
      <QueryClientProvider client={new QueryClient()}>
        <CvRow />
      </QueryClientProvider>,
    );
    expect(await screen.findByText(WARNING)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "I have checked these" }));
    await waitFor(() => expect(screen.queryByText(WARNING)).toBeNull());
    expect(h.reviewed).toHaveBeenCalledOnce();
  });
});
