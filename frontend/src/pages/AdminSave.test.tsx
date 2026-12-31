// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({
  updateAccess: vi.fn(),
  addCredits: vi.fn(),
  setUserPlan: vi.fn(),
  user: {} as Record<string, unknown>,
}));
vi.mock("../api", () => ({
  adminApi: new Proxy(
    {
      listUsers: async () => ({ users: [h.user] }),
      listAiModels: async () => ({ models: [] }),
      getAiSummary: async () => null,
      updateAccess: h.updateAccess,
      addCredits: h.addCredits,
      setUserPlan: h.setUserPlan,
      plans: async () => ({ plans: [{ id: "p1", name: "Plus", daily_credits: 5 }] }),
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
  h.addCredits.mockReset().mockResolvedValue({});
  h.setUserPlan.mockReset().mockResolvedValue({});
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

// B34: the server drops a repeat only if the form sends the same key again.
describe("admin grant forms", () => {
  it("sends the same key when a grant is retried and a new one for a new grant", async () => {
    h.addCredits.mockRejectedValueOnce(new Error("network"));
    render(<AdminPage only="users" />);
    fireEvent.click(await screen.findByText("Riley"));
    const amount = await screen.findByPlaceholderText("Credits");
    const add = screen.getByRole("button", { name: "Add credits" }) as HTMLButtonElement;
    const send = async (n: number) => {
      await waitFor(() => expect(add.disabled).toBe(false));
      fireEvent.click(add);
      await waitFor(() => expect(h.addCredits).toHaveBeenCalledTimes(n));
      return h.addCredits.mock.calls[n - 1][2].key as string;
    };
    fireEvent.change(amount, { target: { value: "50" } });
    const first = await send(1);
    expect(first.length).toBeGreaterThanOrEqual(8);
    expect(await send(2)).toBe(first);
    fireEvent.change(amount, { target: { value: "50" } }); // the form was emptied: a new grant
    expect(await send(3)).not.toBe(first);
  });

  it("keeps the key when the amount changes after a failed send, and shows the server's reason", async () => {
    const detail = "This form was already sent with other values.";
    h.addCredits
      .mockRejectedValueOnce(new Error("network"))
      .mockRejectedValueOnce({ response: { status: 409, data: { detail } } });
    render(<AdminPage only="users" />);
    fireEvent.click(await screen.findByText("Riley"));
    const amount = await screen.findByPlaceholderText("Credits");
    const add = screen.getByRole("button", { name: "Add credits" }) as HTMLButtonElement;
    for (const [n, value] of [
      [1, "50"],
      [2, "80"],
    ] as const) {
      fireEvent.change(amount, { target: { value } });
      await waitFor(() => expect(add.disabled).toBe(false));
      fireEvent.click(add);
      await waitFor(() => expect(h.addCredits).toHaveBeenCalledTimes(n));
    }
    const [first, second] = h.addCredits.mock.calls.map((c) => c[2].key);
    expect(second).toBe(first);
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(detail, expect.anything()));
  });

  it("sends a key with a plan payment, the same one on a retry, also with another amount", async () => {
    h.user.plan_id = "p1";
    h.setUserPlan.mockRejectedValueOnce(new Error("network"));
    await manage();
    fireEvent.change(screen.getByLabelText("Paid, USD (empty: a gift)"), {
      target: { value: "5" },
    });
    const button = screen.getByRole("button", { name: "Save changes" }) as HTMLButtonElement;
    for (const n of [1, 2]) {
      if (n === 2)
        fireEvent.change(screen.getByLabelText("Paid, USD (empty: a gift)"), {
          target: { value: "6" },
        });
      await waitFor(() => expect(button.disabled).toBe(false));
      fireEvent.click(button);
      await waitFor(() => expect(h.setUserPlan).toHaveBeenCalledTimes(n));
    }
    const [first, second] = h.setUserPlan.mock.calls.map((c) => c[2].key);
    expect(first.length).toBeGreaterThanOrEqual(8);
    expect(second).toBe(first);
  });
});
