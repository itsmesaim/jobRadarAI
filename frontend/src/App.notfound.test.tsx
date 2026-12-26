// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import App from "./App";

afterEach(() => {
  cleanup();
  window.history.pushState({}, "", "/");
});

describe("unknown addresses", () => {
  it.each(["/settings/1234", "/nope/deep/path", "/jobs/"])(
    "%s shows Page not found, with a way home",
    (path) => {
      window.history.pushState({}, "", path);
      render(<App />);
      expect(screen.getByRole("heading", { name: "Page not found" })).toBeTruthy();
      expect(screen.getByRole("link", { name: "Go home" }).getAttribute("href")).toBe("/");
      expect(window.location.pathname).toBe(path); // no silent redirect any more
    },
  );
});

describe("known addresses exist", () => {
  it.each(["/welcome", "/settings", "/settings-preview"])(
    "%s is a real route (signed out goes to login, not Page not found)",
    (path) => {
      localStorage.clear();
      window.history.pushState({}, "", path);
      render(<App />);
      expect(screen.queryByRole("heading", { name: "Page not found" })).toBeNull();
      expect(window.location.pathname).toBe("/login");
    },
  );
});
