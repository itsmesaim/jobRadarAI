// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ErrorBoundary } from "./ErrorBoundary";
import { NotFound } from "./NotFound";

afterEach(cleanup);

describe("NotFound", () => {
  it("says the page is not found and offers a way home", () => {
    render(
      <MemoryRouter initialEntries={["/settings/1234"]}>
        <NotFound />
      </MemoryRouter>,
    );
    expect(screen.getByRole("heading", { name: "Page not found" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Go home" }).getAttribute("href")).toBe("/");
  });

  it("can say a job is missing, with its own extra action", () => {
    render(
      <MemoryRouter>
        <NotFound title="Job not found" homeLabel="Back to jobs" extra={<button>Paste it</button>}>
          We could not find this job.
        </NotFound>
      </MemoryRouter>,
    );
    expect(screen.getByRole("heading", { name: "Job not found" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Back to jobs" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Paste it" })).toBeTruthy();
  });
});

describe("ErrorBoundary", () => {
  it("a page that crashes shows a message and a reload button, not a blank screen", () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    const Boom = () => {
      throw new Error("bad data");
    };
    render(
      <ErrorBoundary>
        <Boom />
      </ErrorBoundary>,
    );
    expect(screen.getByRole("alert").textContent).toMatch(/Something went wrong/);
    expect(screen.getByRole("button", { name: "Reload" })).toBeTruthy();
  });

  it("renders its children when nothing is wrong", () => {
    render(
      <ErrorBoundary>
        <p>fine</p>
      </ErrorBoundary>,
    );
    expect(screen.getByText("fine")).toBeTruthy();
  });
});
