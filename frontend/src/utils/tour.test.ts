import { describe, expect, it } from "vitest";
import { TOUR_STEPS, tourView } from "./tour";

describe("tourView", () => {
  it("asks a new user for a CV first, but not while they are on Settings", () => {
    expect(tourView(null, false, "/")).toBe("upload");
    expect(tourView(null, false, "/settings")).toBeNull();
    expect(tourView("sent", false, "/")).toBeNull();
  });
  it("offers the walk through once the CV is in", () => {
    expect(tourView("sent", true, "/settings")).toBe("offer");
    expect(tourView(null, true, "/")).toBe("offer");
  });
  it("shows nothing while the CV is still loading or after it was skipped", () => {
    expect(tourView(null, undefined, "/")).toBeNull();
    expect(tourView("done", false, "/")).toBeNull();
    expect(tourView("done", true, "/settings")).toBeNull();
  });
  it("shows steps on Settings only, and stops at the end", () => {
    expect(tourView(0, true, "/settings")).toBe("step");
    expect(tourView(0, true, "/")).toBeNull();
    expect(tourView(TOUR_STEPS.length, true, "/settings")).toBeNull();
  });
});
