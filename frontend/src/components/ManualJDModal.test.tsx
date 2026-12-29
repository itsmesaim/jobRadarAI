// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import toast from "react-hot-toast";
import { ManualJDModal } from "./ManualJDModal";

const h = vi.hoisted(() => ({ fetch: vi.fn() }));
vi.mock("../api/index", () => ({ scrapeApi: { fetchJobFromUrl: h.fetch }, jobsApi: {} }));
vi.mock("react-hot-toast", () => ({
  default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }),
}));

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

describe("a long page from a link", () => {
  it("says that the end was cut", async () => {
    h.fetch.mockResolvedValue({ title: "Dev", text: "x".repeat(12000), truncated: true });
    open();
    fireEvent.click(screen.getByRole("tab", { name: /link/i }));
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "https://a.example/j" } });
    fireEvent.keyDown(screen.getByRole("textbox"), { key: "Enter" });
    await waitFor(() =>
      expect(toast).toHaveBeenCalledWith(expect.stringContaining("12,000"), expect.anything()),
    );
  });
});
