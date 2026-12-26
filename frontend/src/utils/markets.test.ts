import { describe, expect, it } from "vitest";
import { COUNTRIES, knownCountry, suggestCountry } from "./markets";

describe("country list", () => {
  it("is the world list plus Remote, with Remote first and no repeats", () => {
    expect(COUNTRIES[0]).toBe("Remote");
    expect(new Set(COUNTRIES).size).toBe(COUNTRIES.length);
    expect(COUNTRIES.length).toBe(201);
  });
  it("knows a country however it is cased or spaced, and nothing else", () => {
    expect(knownCountry("  new   zealand ")).toBe("New Zealand");
    expect(knownCountry("REMOTE")).toBe("Remote");
    expect(knownCountry("Panvel")).toBeUndefined();
    expect(knownCountry("")).toBeUndefined();
  });
  it("suggests only when one country fits", () => {
    expect(suggestCountry("Saudi Arab")).toBe("Saudi Arabia");
    expect(suggestCountry("Panvel")).toBeUndefined();
    expect(suggestCountry("Guine")).toBeUndefined(); // Guinea and Guinea-Bissau
    expect(suggestCountry("Ind")).toBeUndefined(); // too short
  });
});
