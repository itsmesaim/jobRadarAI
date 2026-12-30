import { describe, expect, it } from "vitest";
import { LIMITS, longField, newRoleProblem, roleProblem, splitList } from "./limits";

describe("role rules", () => {
  it.each(["C++", "C#", ".NET Developer", "UI/UX", "R&D", "مهندس برمجيات", "ASP.NET/C# Dev"])(
    "%s is a title",
    (role) => expect(roleProblem(role)).toBeNull(),
  );
  it.each(["123", "Dev 🚀", "https://x.test", "www.jobs.ie", "bit.ly/abc", "a\u0000b"])(
    "%j is not",
    (role) => expect(roleProblem(role)).toBeTruthy(),
  );
  it("splits pasted text on commas and new lines only", () => {
    expect(splitList("Data Analyst,UI/UX\nR&D; lead,\n")).toEqual([
      "Data Analyst",
      "UI/UX",
      "R&D; lead",
    ]);
  });
  it("says the length and the limit", () => {
    expect(newRoleProblem("Role", "x".repeat(81))).toBe("Role is 81 characters. The limit is 80.");
  });
  it("does not complain about a value that is already saved", () => {
    const saved = { nationality: "n".repeat(200) };
    const rule = { nationality: ["Nationality", LIMITS.nationality] } as const;
    expect(longField(saved, saved, rule)).toBeNull();
    expect(longField({ nationality: "n".repeat(61) }, saved, rule)).toContain("61");
  });
});
