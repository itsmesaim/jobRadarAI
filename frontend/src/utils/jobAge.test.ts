import { describe, expect, it } from "vitest";
import { ageLabel } from "./jobAge";

describe("ageLabel", () => {
  it("says which date the age counts from", () => {
    expect(ageLabel({ age_days: 12, age_basis: "posted" })).toBe("Posted 12 days ago");
    expect(ageLabel({ age_days: 12, age_basis: "added" })).toBe("Added 12 days ago");
  });
  it("handles today and one day", () => {
    expect(ageLabel({ age_days: 0, age_basis: "added" })).toBe("Added today");
    expect(ageLabel({ age_days: 1, age_basis: "posted" })).toBe("Posted 1 day ago");
  });
  it("has nothing to say for an older server reply", () => {
    expect(ageLabel({})).toBe("");
  });
});
