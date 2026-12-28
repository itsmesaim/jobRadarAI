// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({ packs: [] as object[] }));
vi.mock("../api/index", () => ({
  userApi: {
    getNotifications: async () => ({
      unseen_count: 1,
      notifications: [{ key: "k", kind: "apply_soon", message: "Apply soon", link: "/" }],
    }),
  },
  jobsApi: { listApplyPacks: async () => ({ jobs: h.packs }) },
}));
vi.mock("./InstallApp", () => ({ InstallApp: () => null }));

import { Navbar } from "./Navbar";

afterEach(cleanup);

const mount = () =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <Navbar />
      </MemoryRouter>
    </QueryClientProvider>,
  );

describe("top bar counts", () => {
  it("shows the bell's count once", async () => {
    h.packs = [];
    mount();
    expect(await screen.findAllByText("1")).toHaveLength(1);
  });

  it("a second 1 is the built-CVs badge, not the bell again", async () => {
    h.packs = [{ id: "j", title: "Dev", cv_generated_at: "2026-12-01" }];
    mount();
    await screen.findByText("1", { selector: ".cv-history-badge" });
    const ones = await screen.findAllByText("1");
    expect(ones.map((e) => e.className).sort()).toEqual([
      "cv-history-badge",
      "notification-bell-badge",
    ]);
  });
});
