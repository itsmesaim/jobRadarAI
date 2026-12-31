// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import toast from "react-hot-toast";

const h = vi.hoisted(() => ({ login: vi.fn(), me: vi.fn() }));
vi.mock("../api/index", () => ({ authApi: h }));
vi.mock("react-hot-toast", () => ({
  default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }),
}));

import { useAuthStore } from "../hooks/useStores";
import { loadDraft, saveDraft } from "../utils/drafts";
import { LoginPage } from "./Login";

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  useAuthStore.setState({ token: null, user: null });
  h.me.mockResolvedValue({ id: "u1", name: "Riley" });
});
afterEach(cleanup);

const signIn = () => {
  const view = render(
    <MemoryRouter initialEntries={["/login?next=%2Fkanban"]}>
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route path="/kanban" element={<p>the board</p>} />
      </Routes>
    </MemoryRouter>,
  );
  const type = (selector: string, value: string) =>
    fireEvent.change(view.container.querySelector(selector)!, { target: { value } });
  type("input[type=email]", "riley@example.com");
  type("input[type=password]", "password123");
  fireEvent.keyDown(view.container.querySelector("input[type=password]")!, { key: "Enter" });
};

describe("signing in", () => {
  it("shows the server's message for a wrong password and keeps no token", async () => {
    h.login.mockRejectedValue({
      response: { status: 401, data: { detail: "Invalid email or password." } },
    });
    signIn();
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Invalid email or password."));
    expect(localStorage.getItem("token")).toBeNull();
    expect(screen.queryByText("the board")).toBeNull();
  });

  it("saves the token and goes back to the page that asked", async () => {
    h.login.mockResolvedValue({ access_token: "tok-1" });
    signIn();
    expect(await screen.findByText("the board")).toBeTruthy();
    expect(h.login).toHaveBeenCalledWith("riley@example.com", "password123");
    expect(localStorage.getItem("token")).toBe("tok-1");
    expect(useAuthStore.getState().user?.name).toBe("Riley");
  });

  it.each([
    ["another account", "u2", null],
    ["the same account", "u1", "half a question"],
  ])("drops unsent text typed by %s only if it is not this one", async (_, typist, left) => {
    useAuthStore.setState({ user: { id: typist } });
    saveDraft("chat:j1", "half a question");
    h.login.mockResolvedValue({ access_token: "tok-1" });
    signIn();
    await screen.findByText("the board");
    expect(loadDraft("chat:j1")).toBe(left);
  });
});
