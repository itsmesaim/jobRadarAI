import { describe, expect, it } from "vitest";
import { LEGACY_GROUP_IDS, resolveSection, SETTINGS_SECTIONS } from "./sections";

describe("settings sections", () => {
  it("has the seven sections in order", () => {
    expect(SETTINGS_SECTIONS.map((s) => s.id)).toEqual([
      "profile",
      "job-search",
      "countries",
      "documents",
      "ai",
      "notifications",
      "account",
    ]);
  });

  it("maps every old ?group= id so tour and nudge links still land somewhere", () => {
    expect(LEGACY_GROUP_IDS).toEqual({
      you: "profile",
      search: "job-search",
      ai: "ai",
      notifications: "notifications",
      account: "account",
      help: "account",
      data: "account",
    });
    for (const old of Object.keys(LEGACY_GROUP_IDS)) {
      expect(SETTINGS_SECTIONS.some((s) => s.id === resolveSection(old))).toBe(true);
    }
  });

  it("accepts a new id, and gives null for nothing or nonsense", () => {
    expect(resolveSection("countries")).toBe("countries");
    expect(resolveSection("")).toBeNull();
    expect(resolveSection(null)).toBeNull();
    expect(resolveSection("nope")).toBeNull();
  });
});
