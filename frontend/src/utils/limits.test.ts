import { describe, expect, it } from "vitest";
import {
  LIMITS,
  longField,
  newRoleProblem,
  roleProblem,
  splitList,
  contactProblem,
} from "./limits";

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

describe("name and location on the CV", () => {
  const saved = { name: "Riley", cv_location: "Dublin" };
  it.each([
    [{ ...saved, name: " " }, /at least 2/],
    [{ ...saved, name: "x".repeat(81) }, /The limit is 80/],
    [{ ...saved, name: "12345" }, /at least one letter/],
    [{ ...saved, cv_location: "x".repeat(101) }, /The limit is 100/],
    [{ ...saved, cv_location: "www.a.com" }, /web address/],
  ])("refuses %j", (draft, why) => expect(contactProblem(draft, saved)).toMatch(why));

  it("allows an empty location, and any name that is already saved", () => {
    expect(contactProblem({ ...saved, cv_location: "" }, saved)).toBeNull();
    const old = { name: "R", cv_location: "" };
    expect(contactProblem({ ...old, cv_location: "Cork" }, old)).toBeNull();
  });
});
