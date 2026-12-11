// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ManualJDModal } from "./ManualJDModal";

afterEach(cleanup);

function open() {
  const onClose = vi.fn();
  render(<ManualJDModal onClose={onClose} onAdded={() => {}} />);
  return onClose;
}

describe("Add a job dialog", () => {
  it("closes on Escape", () => {
    const onClose = open();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("closes on a click outside the card", () => {
    const onClose = open();
    fireEvent.click(screen.getByRole("dialog"));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("stays open on a click inside the card", () => {
    const onClose = open();
    fireEvent.click(screen.getByText("Add a job"));
    expect(onClose).not.toHaveBeenCalled();
  });

  it("other keys do nothing, and the listener is removed on unmount", () => {
    const onClose = vi.fn();
    const { unmount } = render(<ManualJDModal onClose={onClose} onAdded={() => {}} />);
    fireEvent.keyDown(window, { key: "a" });
    unmount();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).not.toHaveBeenCalled();
  });
});
