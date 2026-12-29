// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it } from "vitest";
import { LoginPage } from "./Login";

afterEach(cleanup);
const mount = (url: string) =>
  render(
    <MemoryRouter initialEntries={[url]}>
      <LoginPage />
    </MemoryRouter>,
  );

describe("sign in after the session ended", () => {
  it("says so", () => {
    mount("/login?next=%2Fjobs%2Fj1&reason=expired");
    expect(screen.getByRole("status").textContent).toContain("Your session ended");
  });

  it("says nothing on a normal visit", () => {
    mount("/login");
    expect(screen.queryByRole("status")).toBeNull();
  });
});
