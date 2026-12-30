// @vitest-environment jsdom
import { act, cleanup, render, screen } from "@testing-library/react";
import toast from "react-hot-toast";
import { afterEach, expect, it } from "vitest";
import { AppToaster } from "./AppToaster";

window.matchMedia = () =>
  ({ matches: false, addEventListener() {}, removeEventListener() {} }) as never;
afterEach(() => {
  act(() => toast.remove());
  cleanup();
});

it("shows the same message once, however often it is raised", () => {
  render(<AppToaster />);
  act(() => {
    for (let i = 0; i < 6; i++) toast.error("Failed to update");
  });
  expect(screen.getAllByText("Failed to update")).toHaveLength(1);
});

it("still shows different messages together", () => {
  render(<AppToaster />);
  act(() => {
    toast.success("Saved");
    toast.error("Failed to update");
  });
  expect(screen.getByText("Saved") && screen.getByText("Failed to update")).toBeTruthy();
});
