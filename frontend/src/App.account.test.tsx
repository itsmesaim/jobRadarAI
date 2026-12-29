// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({ me: vi.fn() }));
vi.mock("./api/index", () => {
  const never = () => new Proxy({}, { get: () => () => new Promise(() => {}), has: () => true });
  return {
    authApi: { me: h.me },
    jobsApi: never(),
    cvApi: never(),
    userApi: never(),
    crawlerApi: never(),
    supportApi: never(),
    adminApi: never(),
    announcementsApi: never(),
    hasCv: () => true,
  };
});

import App from "./App";
import { useAuthStore } from "./hooks/useStores";

afterEach(() => {
  cleanup();
  useAuthStore.setState({ token: null, user: null });
});

describe("the account request fails", () => {
  it.each(["/", "/settings", "/kanban", "/welcome"])(
    "%s shows a message and Try again, not an endless loading page",
    async (path) => {
      window.matchMedia = () =>
        ({ matches: false, addEventListener() {}, removeEventListener() {} }) as never;
      h.me.mockReset().mockRejectedValue(new Error("500"));
      window.history.pushState({}, "", path);
      useAuthStore.setState({ token: "t", user: null });
      render(<App />);
      expect(await screen.findByText(/Could not load your account/)).toBeTruthy();
      h.me.mockReturnValue(new Promise(() => {}));
      fireEvent.click(screen.getByRole("button", { name: "Try again" }));
      await waitFor(() => expect(h.me).toHaveBeenCalledTimes(2));
      expect(screen.queryByText(/Could not load your account/)).toBeNull();
    },
  );
});
