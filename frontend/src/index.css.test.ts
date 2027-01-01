// @ts-expect-error no node types in this project; vitest runs in node
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

describe("buttons", () => {
  it("show where the keyboard is", () => {
    const css = String(readFileSync("src/index.css", "utf8"));
    expect(css).toMatch(/\.btn:focus-visible\s*\{[^}]*outline:\s*2px solid/);
  });
});

describe("light mode colours", () => {
  const css = String(readFileSync("src/index.css", "utf8"));
  const light = css.slice(css.indexOf(":root {"), css.indexOf(".dark {"));
  const hex = (name: string): string => {
    const value = new RegExp(`${name}:\\s*(#[0-9a-f]{6}|var\\((--[\\w-]+)\\))`).exec(light)!;
    return value[2] ? hex(value[2]) : value[1];
  };
  const luminance = (color: string) =>
    [1, 3, 5]
      .map((i) => parseInt(color.slice(i, i + 2), 16) / 255)
      .map((c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4))
      .reduce((sum, c, i) => sum + c * [0.2126, 0.7152, 0.0722][i], 0);
  const contrast = (a: string, b: string) => {
    const [dark, bright] = [luminance(a), luminance(b)].sort((x, y) => x - y);
    return (bright + 0.05) / (dark + 0.05);
  };
  const surfaces = ["page", "secondary", "card", "hover"].map((s) => `--bg-${s}`);
  const tints = ["--accent-light", "--success-bg", "--warning-bg", "--danger-bg", "--purple-bg"];

  it.each([
    "--text",
    "--text-secondary",
    "--text-muted",
    "--accent",
    "--success",
    "--stamp-teal",
    "--warning",
    "--visa-gold",
    "--danger",
    "--stamp-red",
    "--purple",
    "--status-saved",
    "--status-followup",
    "--score-low",
  ])("%s can be read on every light surface", (name) => {
    const poor = [...surfaces, "--bg", ...tints].filter((s) => contrast(hex(name), hex(s)) < 4.5);
    expect(poor).toEqual([]);
  });
});
