// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({
  adminApi: {
    healthReport: vi.fn(),
    billing: vi.fn(),
    inbox: vi.fn(),
    systemLog: vi.fn(),
    listUsers: vi.fn(),
    grantCredits: vi.fn(),
    addCredits: vi.fn(),
    inboxReply: vi.fn(),
  },
  toast: { success: vi.fn(), error: vi.fn() },
}));
vi.mock("../api", () => ({ adminApi: h.adminApi }));
vi.mock("react-hot-toast", () => ({ toast: h.toast }));

import { AdminOps } from "./AdminOps";

beforeEach(() => {
  vi.clearAllMocks();
  h.adminApi.inbox.mockResolvedValue({
    open_count: 1,
    messages: [{ id: "m1", user_id: "u1", email: "a@x.com", kind: "more_credits", status: "open" }],
  });
  h.adminApi.billing.mockResolvedValue({ providers: [] });
  h.adminApi.healthReport.mockResolvedValue(null);
  h.adminApi.systemLog.mockResolvedValue(null);
  h.adminApi.listUsers.mockResolvedValue({ users: [] });
});
afterEach(cleanup);

const grant = async () => {
  render(<AdminOps basePath="/adm" only="inbox" />);
  fireEvent.click(await screen.findByText("Grant credits"));
  fireEvent.click(screen.getByText("Add credits and email the user"));
};

describe("granting credits from a message", () => {
  it("says the credits were added when only the email failed, and closes the form", async () => {
    h.adminApi.grantCredits.mockResolvedValue({ email_sent: false });
    await grant();
    await waitFor(() =>
      expect(h.toast.error).toHaveBeenCalledWith(
        "Credits added. The email did not go out.",
        expect.anything(),
      ),
    );
    expect(screen.queryByText("Add credits and email the user")).toBeNull();
  });

  it("sends the same key when pressed again after a lost answer", async () => {
    h.adminApi.grantCredits
      .mockRejectedValueOnce(new Error("lost"))
      .mockResolvedValue({ email_sent: true });
    await grant();
    await waitFor(() => expect(h.toast.error).toHaveBeenCalled());
    fireEvent.click(screen.getByText("Add credits and email the user"));
    await waitFor(() => expect(h.toast.success).toHaveBeenCalled());
    const keys = h.adminApi.grantCredits.mock.calls.map((c) => c[2].key);
    expect(keys[0]).toBeTruthy();
    expect(keys[1]).toBe(keys[0]);
    expect(h.adminApi.addCredits).not.toHaveBeenCalled();
  });
});
