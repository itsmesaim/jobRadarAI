// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({ resetData: vi.fn(), exportData: vi.fn(), error: vi.fn() }));
vi.mock("../../api/index", () => ({ userApi: h }));
vi.mock("react-hot-toast", () => ({ default: { success: vi.fn(), error: h.error } }));

import { ResetDataDialog } from "./ResetDataDialog";

const assign = vi.fn();
beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  vi.stubGlobal("location", { assign });
  URL.createObjectURL = () => "blob:x";
  URL.revokeObjectURL = () => {};
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ResetDataDialog onClose={() => {}} />
    </QueryClientProvider>,
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const button = () => screen.getByRole("button", { name: "Reset my data" }) as HTMLButtonElement;
const fill = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });

describe("Reset my data", () => {
  it("offers the download before anything is deleted", async () => {
    h.exportData.mockResolvedValue({});
    fireEvent.click(screen.getByRole("button", { name: "Download my data first" }));
    await waitFor(() => expect(h.exportData).toHaveBeenCalled());
    expect(h.resetData).not.toHaveBeenCalled();
  });

  it("needs the password and the word RESET", () => {
    fill("Your password", "pw");
    expect(button().disabled).toBe(true);
    fill("Type RESET", "reset");
    expect(button().disabled).toBe(true);
    fill("Type RESET", "RESET");
    expect(button().disabled).toBe(false);
  });

  it("starts over like a new account, still signed in", async () => {
    h.resetData.mockResolvedValue({ jobs_deleted: 2 });
    for (const key of ["token", "theme", "jobradar_welcomed", "candour_tour:u1", "draft:u1:j1"])
      localStorage.setItem(key, "x");
    fill("Your password", "pw");
    fill("Type RESET", "RESET");
    fireEvent.click(button());
    await waitFor(() => expect(assign).toHaveBeenCalledWith("/welcome"));
    expect(h.resetData).toHaveBeenCalledWith("pw", "RESET");
    expect(Object.keys(localStorage).sort()).toEqual(["theme", "token"]);
  });

  it("shows why the server refused and changes nothing", async () => {
    h.resetData.mockRejectedValue({ response: { data: { detail: "A search is running." } } });
    localStorage.setItem("jobradar_welcomed", "1");
    fill("Your password", "pw");
    fill("Type RESET", "RESET");
    fireEvent.click(button());
    await waitFor(() => expect(h.error).toHaveBeenCalledWith("A search is running."));
    expect(localStorage.getItem("jobradar_welcomed")).toBe("1");
    expect(assign).not.toHaveBeenCalled();
  });
});
