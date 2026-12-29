// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AdminOps } from "./AdminOps";

const h = vi.hoisted(() => ({
  adminApi: {
    healthReport: vi.fn(),
    billing: vi.fn(),
    inbox: vi.fn(),
    systemLog: vi.fn(),
    listUsers: vi.fn(),
    setInboxStatus: vi.fn(),
  },
}));
vi.mock("../api/index", () => h);

const message = {
  id: "1",
  email: "a@example.com",
  kind: "contact",
  status: "open",
  message: "Please help",
  created_at: "2026-01-01T00:00:00Z",
};
const open = () => render(<AdminOps basePath="/adm" only="inbox" />);

beforeEach(() => {
  h.adminApi.healthReport.mockRejectedValue(new Error("down"));
  h.adminApi.billing.mockRejectedValue(new Error("down"));
  h.adminApi.systemLog.mockRejectedValue(new Error("down"));
  h.adminApi.inbox.mockResolvedValue({ open_count: 1, messages: [message] });
  h.adminApi.listUsers.mockResolvedValue({ users: [] });
});
afterEach(cleanup);

describe("Messages", () => {
  it("shows the messages even when billing fails", async () => {
    open();
    expect(await screen.findByText("Please help")).toBeTruthy();
  });

  it("says it is loading, never that there is nothing", () => {
    h.adminApi.inbox.mockReturnValue(new Promise(() => {}));
    open();
    expect(screen.getByText("Loading...")).toBeTruthy();
    expect(screen.queryByText(/No open messages/)).toBeNull();
  });

  it("shows a failure with a retry, never an empty inbox", async () => {
    h.adminApi.inbox.mockRejectedValueOnce(new Error("down"));
    open();
    expect((await screen.findByRole("alert")).textContent).toMatch(/Could not load/);
    expect(screen.queryByText(/No open messages/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Please help")).toBeTruthy();
  });

  it("says there is nothing only when the inbox really is empty", async () => {
    h.adminApi.inbox.mockResolvedValue({ open_count: 0, messages: [] });
    open();
    expect(await screen.findByText(/No open messages/)).toBeTruthy();
  });
});
