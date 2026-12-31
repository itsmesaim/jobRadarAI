// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({ defaultTimezone: vi.fn(async () => {}) }));
vi.mock("../api/index", () => ({ userApi: h }));
vi.mock("../pages/welcome/Wizard", () => ({ Wizard: () => null }));
import { WelcomePage } from "../pages/Welcome";
import { useBrowserTimezone } from "./useBrowserTimezone";

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

it("offers the browser's timezone once, to the call that only fills an empty one", async () => {
  function App() {
    useBrowserTimezone();
    return null;
  }
  render(
    <QueryClientProvider client={new QueryClient()}>
      <App />
    </QueryClientProvider>,
  );
  await waitFor(() => expect(h.defaultTimezone).toHaveBeenCalledTimes(1));
  expect(h.defaultTimezone).toHaveBeenCalledWith(Intl.DateTimeFormat().resolvedOptions().timeZone);
});

it("is sent from the first setup page too, before a CV is read there", async () => {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <WelcomePage />
    </QueryClientProvider>,
  );
  await waitFor(() => expect(h.defaultTimezone).toHaveBeenCalledTimes(1));
});
