import { describe, expect, it } from "vitest";
import { plural } from "./plural";

describe("plural", () => {
  it("is singular only for exactly one", () => {
    expect(plural(1, "search", "searches")).toBe("1 search");
    expect(plural(0, "search", "searches")).toBe("0 searches");
    expect(plural(2, "rating")).toBe("2 ratings");
    expect(plural(1, "rating")).toBe("1 rating");
  });
});
