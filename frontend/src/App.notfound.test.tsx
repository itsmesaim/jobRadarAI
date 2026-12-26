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
