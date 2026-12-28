// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({
  userApi: {
    getCalibration: vi.fn(),
    deleteCalibrationFeedback: vi.fn(),
    deleteCalibrationRules: vi.fn(),
    regenerateCalibrationNotes: vi.fn(),
  },
  ask: vi.fn(),
  error: vi.fn(),
}));
vi.mock("../../../api/index", () => h);
vi.mock("../../../components/askConfirm", () => ({ askConfirm: h.ask }));
vi.mock("react-hot-toast", () => ({ default: { success: vi.fn(), error: h.error } }));

import { RatingCalibration } from "./RatingCalibration";

const data = {
  rules: ["Ignore cloud certifications."],
  min_feedback: 3,
  updated_at: null,
  feedback: [
    {
      job_id: "j1",
      title: "Data Engineer",
      company: "Acme",
      direction: "high",
      comment: "needs 8 years",
      stars: 2,
      created_at: null,
    },
  ],
};

const mount = () =>
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <RatingCalibration />
    </QueryClientProvider>,
  );
const button = (name: string) => screen.findByRole("button", { name });

beforeEach(() => {
  vi.clearAllMocks();
  h.userApi.getCalibration.mockResolvedValue(data);
  h.userApi.deleteCalibrationFeedback.mockResolvedValue(undefined);
  h.userApi.deleteCalibrationRules.mockResolvedValue(undefined);
  h.ask.mockResolvedValue(true);
});
afterEach(cleanup);

describe("RatingCalibration", () => {
  it("lists job, direction, comment and stars", async () => {
    mount();
    expect(await screen.findByText("Data Engineer")).toBeTruthy();
    expect(screen.getByText(/Too high · 2\/5 stars/)).toBeTruthy();
    expect(screen.getByText("needs 8 years")).toBeTruthy();
  });

  it.each([
    "Delete feedback on Data Engineer",
    "Delete rule: Ignore cloud certifications.",
    "Delete all rules",
  ])("%s asks first and does nothing on no", async (name) => {
    h.ask.mockResolvedValue(false);
    mount();
    fireEvent.click(await button(name));
    await waitFor(() => expect(h.ask).toHaveBeenCalled());
    expect(h.userApi.deleteCalibrationFeedback).not.toHaveBeenCalled();
    expect(h.userApi.deleteCalibrationRules).not.toHaveBeenCalled();
  });

  it("deletes what was confirmed and reloads", async () => {
    mount();
    fireEvent.click(await button("Delete feedback on Data Engineer"));
    await waitFor(() => expect(h.userApi.deleteCalibrationFeedback).toHaveBeenCalledWith("j1"));
    await waitFor(() => expect(h.userApi.getCalibration).toHaveBeenCalledTimes(2));
    fireEvent.click(await button("Delete rule: Ignore cloud certifications."));
    await waitFor(() =>
      expect(h.userApi.deleteCalibrationRules).toHaveBeenCalledWith({
        rule: "Ignore cloud certifications.",
      }),
    );
  });

  it("says why a delete failed", async () => {
    h.userApi.deleteCalibrationRules.mockRejectedValue({
      response: { data: { detail: "That rule is not there any more." } },
    });
    mount();
    fireEvent.click(await button("Delete all rules"));
    await waitFor(() => expect(h.error).toHaveBeenCalledWith("That rule is not there any more."));
  });

  it("shows empty states", async () => {
    h.userApi.getCalibration.mockResolvedValue({ ...data, rules: [], feedback: [] });
    mount();
    expect(await screen.findByText(/No rules in use/)).toBeTruthy();
    expect(screen.getByText(/No feedback yet/)).toBeTruthy();
    expect(((await button("Refresh rules")) as HTMLButtonElement).disabled).toBe(true);
  });

  it("offers a retry when loading fails", async () => {
    h.userApi.getCalibration.mockRejectedValueOnce(new Error("down"));
    mount();
    fireEvent.click(await button("Try again"));
    expect(await screen.findByText("Data Engineer")).toBeTruthy();
  });
});
