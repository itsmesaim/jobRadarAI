// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it } from "vitest";
import { LandingPage } from "../pages/Landing";
import { AuthStage } from "./AuthStage";

afterEach(cleanup);

it("says what the second assistant does, and that the user has the last look", () => {
  const { container } = render(<AuthStage />);
  expect(container.querySelector(".wf-caption")?.textContent).toBe(
    "Candour writes your CV, has a second assistant check it, and fixes what it finds. You review it, then apply.",
  );
  expect(screen.getByRole("img").getAttribute("aria-label")).not.toMatch(/until it is right/);
});

it("the home page does not promise endless checking either", () => {
  const { container } = render(
    <MemoryRouter>
      <LandingPage />
    </MemoryRouter>,
  );
  expect(container.textContent).not.toMatch(/until it is right|sends it back/i);
});
