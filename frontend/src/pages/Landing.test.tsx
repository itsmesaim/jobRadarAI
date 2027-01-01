// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it } from "vitest";
import { LandingPage } from "./Landing";

afterEach(cleanup);
const mount = () =>
  render(
    <MemoryRouter>
      <LandingPage />
    </MemoryRouter>,
  );

it("shows another example job when it is picked", () => {
  mount();
  fireEvent.click(screen.getByRole("button", { name: /Growth Analyst/ }));
  expect(screen.getByRole("heading", { name: "Growth Analyst" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "What would change that?" }));
  expect(screen.getByRole("status").textContent).toMatch(/Mixpanel/);
});

it("says the jobs are made up and sends people to sign up", () => {
  mount();
  expect(screen.getByText(/Made-up jobs/)).toBeTruthy();
  for (const link of screen.getAllByRole("link", { name: "Upload your CV" }))
    expect(link.getAttribute("href")).toBe("/login?mode=register");
});

it("says which jobs are scored on their own, and that the rest are up to you", () => {
  const text = mount().container.textContent ?? "";
  expect(text).not.toMatch(/every job is scored/i);
  expect(text).toMatch(/best new matches are scored[^.]* automatically/i);
  expect(text).toMatch(/you can score the rest/i);
});

it("names LangSmith among those who may see a CV", () => {
  mount();
  const row = screen.getByText(/^LangSmith/).parentElement!.textContent;
  expect(row).toMatch(/only if/i);
  expect(row).toMatch(/your CV/);
});
