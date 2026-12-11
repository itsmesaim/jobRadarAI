import { describe, expect, it } from "vitest";
import { hasCv } from "./index";

describe("hasCv", () => {
  it("is false for the empty 200 a user with no CV gets", () => {
    expect(hasCv({ filename: null, uploaded_at: null, structured: null })).toBe(false);
    expect(hasCv(null)).toBe(false);
    expect(hasCv(undefined)).toBe(false);
  });
  it("is true once a CV exists", () => {
    expect(hasCv({ filename: "cv.pdf", uploaded_at: "x", structured: { skills: [] } })).toBe(true);
    expect(hasCv({ filename: null, structured: { skills: [] } })).toBe(true);
  });
});
