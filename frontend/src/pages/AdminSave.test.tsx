// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({ updateAccess: vi.fn(), user: {} as Record<string, unknown> }));
vi.mock("../api", () => ({
  adminApi: new Proxy(
    {
      listUsers: async () => ({ users: [h.user] }),
      listAiModels: async () => ({ models: [] }),
      getAiSummary: async () => null,
      updateAccess: h.updateAccess,
    } as Record<string, unknown>,
    { get: (t, m: string) => (m in t ? t[m] : async () => ({})) },
  ),
}));
vi.mock("react-hot-toast", () => {
  const toast = { success: vi.fn(), error: vi.fn() };
  return { toast, default: toast };
});

import { useAuthStore } from "../hooks/useStores";
import toast from "react-hot-toast";
import { AdminPage } from "./Admin";

window.matchMedia = () =>
  ({ matches: false, addEventListener() {}, removeEventListener() {} }) as never;

beforeEach(() => {
  h.updateAccess.mockReset().mockResolvedValue({});
  // An ended pass and private limits: the shapes that used to leak into a note save.
  h.user = {
    id: "u2",
    name: "Riley",
    email: "riley@example.com",
    full_access_until: "2026-01-01T00:00:00+00:00",
    search_limit: 9,
    rating_limit: 9,
    daily_token_limit: 7000,
    monthly_token_limit: 70000,
    searches_used: 0,
    ratings_used: 0,
    admin_notes: "",
  };
  useAuthStore.setState({ user: { id: "a", name: "Boss", isAdmin: true, adminBasePath: "/adm" } });
});
afterEach(cleanup);

const manage = async () => {
  render(<AdminPage only="users" />);
  fireEvent.click(await screen.findByText("Riley"));
  fireEvent.click(await screen.findByRole("button", { name: "Manage access" }));
};
const save = async () => {
  fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
  await waitFor(() => expect(h.updateAccess).toHaveBeenCalled());
  return h.updateAccess.mock.calls[0];
};

describe("admin Save button", () => {
  it("sends only the note when only the note changed", async () => {
    await manage();
    fireEvent.change(screen.getByPlaceholderText("Internal notes..."), {
      target: { value: "called them" },
    });
    expect(await save()).toEqual(["/adm", "u2", { notes: "called them" }]);
  });

  it("Full (12h) on a live pass restarts it and shows the new end time", async () => {
    h.user.full_access_until = new Date(Date.now() + 3600e3).toISOString();
    const end = "2030-05-05T12:00:00+00:00";
    h.updateAccess.mockResolvedValue({ full_access_until: end });
    await manage();
    fireEvent.click(screen.getByRole("button", { name: "Full (12h)" }));
    expect((await save())[2]).toEqual({ full_access_duration_hours: 12 });
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(
        expect.stringContaining(new Date(end).toLocaleString()),
      ),
    );
  });

  it("Free tier asks for a reset and sends no limits", async () => {
    await manage();
    fireEvent.click(screen.getByRole("button", { name: "Free tier" }));
    expect(screen.queryByLabelText("Free credits per month")).toBeNull();
    expect(screen.queryByDisplayValue("250")).toBeNull();
    expect((await save())[2]).toEqual({ full_access: false, reset_limits: true });
  });
});
