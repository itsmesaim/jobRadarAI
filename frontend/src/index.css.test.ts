// @ts-expect-error no node types in this project; vitest runs in node
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

describe("buttons", () => {
  it("show where the keyboard is", () => {
    const css = String(readFileSync("src/index.css", "utf8"));
    expect(css).toMatch(/\.btn:focus-visible\s*\{[^}]*outline:\s*2px solid/);
  });
});
