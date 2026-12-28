// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it } from "vitest";
import { useAuthStore } from "../hooks/useStores";
import { CookiesPage as Cookies } from "../pages/Cookies";
import { PrivacyPage as Privacy } from "../pages/Privacy";
import { TermsPage as Terms } from "../pages/Terms";

afterEach(cleanup);

const pages = [
  ["/privacy", Privacy],
  ["/terms", Terms],
  ["/cookies", Cookies],
] as const;

describe.each(pages)("%s", (_path, Page) => {
  const mount = (token: string | null) => {
    useAuthStore.setState({ token });
    render(
      <MemoryRouter>
        <Page />
      </MemoryRouter>,
    );
  };

  it("offers Log in when signed out", () => {
    mount(null);
    expect(screen.getByRole("link", { name: "Log in" }).getAttribute("href")).toBe("/login");
  });

  it("goes back to the app when signed in", () => {
    mount("t");
    expect(screen.queryByRole("link", { name: "Log in" })).toBeNull();
    expect(screen.getByRole("link", { name: "Back to your jobs" }).getAttribute("href")).toBe("/");
  });
});
