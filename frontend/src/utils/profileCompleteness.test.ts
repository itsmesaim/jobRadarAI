import { describe, expect, it } from "vitest";
import type { CVData, Market } from "../types";
import { DEFAULT_PREFS } from "./defaultPrefs";
import {
  getMissingProfileFields,
  getReadyGaps,
  newlyNotReady,
  needsAnswer,
} from "./profileCompleteness";

const cv = { filename: "cv.pdf" } as unknown as CVData;
const card = (country: string, over: Partial<Market> = {}): Market => ({
  country,
  cities: [],
  active: true,
  sponsorship: "",
  visa_type: "",
  salary_amount: null,
  salary_currency: "",
  salary_period: "",
  ...over,
});
const prefs = (over = {}) => ({
  ...DEFAULT_PREFS,
  primary_role: "Engineer",
  experience_level: "mid" as const,
  nationality: "Indian",
  visa_status: "Stamp 1G",
  markets: [card("Ireland", { sponsorship: "needed" })],
  ...over,
});

describe("new Ready rule", () => {
  it("is ready when everything is answered", () => {
    expect(getReadyGaps(cv, prefs())).toEqual([]);
  });

  it("no longer asks for the free-text visa status", () => {
    const p = prefs({ visa_status: "" });
    expect(getMissingProfileFields(cv, p).map((f) => f.key)).toContain("visa_status"); // old rule
    expect(getReadyGaps(cv, p)).toEqual([]); // new rule
  });

  it("asks once per switched-on country, naming the country", () => {
    const p = prefs({
      markets: [card("Ireland", { sponsorship: "needed" }), card("Germany"), card("France")],
    });
    expect(getReadyGaps(cv, p).map((g) => [g.key, g.label])).toEqual([
      ["sponsorship:Germany", "Say if you can work in Germany"],
      ["sponsorship:France", "Say if you can work in France"],
    ]);
    expect(getReadyGaps(cv, p).every((g) => g.section === "countries")).toBe(true);
  });

  it("Remote and switched-off countries are never asked", () => {
    expect(needsAnswer(card("Remote"))).toBe(false);
    expect(needsAnswer(card("Germany", { active: false }))).toBe(false);
    const p = prefs({
      markets: [
        card("Ireland", { sponsorship: "complicated" }),
        card("Remote"),
        card("Germany", { active: false }),
      ],
    });
    expect(getReadyGaps(cv, p)).toEqual([]);
  });

  it("still needs the CV, role, a country, level and nationality, each with a plain reason", () => {
    const gaps = getReadyGaps(
      null,
      prefs({ primary_role: " ", markets: [], nationality: "", experience_level: "" }),
    );
    expect(gaps.map((g) => g.key)).toEqual([
      "cv",
      "primary_role",
      "markets",
      "experience_level",
      "nationality",
    ]);
    expect(gaps.every((g) => g.label.length > 8)).toBe(true);
  });
});

describe("who the change would affect", () => {
  it("someone ready today with an unanswered country becomes not ready, with the reason", () => {
    const p = prefs({ markets: [card("Ireland", { sponsorship: "needed" }), card("Germany")] });
    expect(getMissingProfileFields(cv, p)).toEqual([]);
    expect(newlyNotReady(cv, p).map((g) => g.label)).toEqual(["Say if you can work in Germany"]);
  });

  it("is empty for someone ready under both rules", () => {
    expect(newlyNotReady(cv, prefs())).toEqual([]);
  });

  it("is empty for someone who was not ready already", () => {
    expect(newlyNotReady(null, prefs({ markets: [card("Germany")] }))).toEqual([]);
  });

  it("someone with no visa text but all countries answered was not ready before and is now", () => {
    const p = prefs({ visa_status: "" });
    expect(getMissingProfileFields(cv, p)).not.toEqual([]);
    expect(getReadyGaps(cv, p)).toEqual([]);
    expect(newlyNotReady(cv, p)).toEqual([]);
  });
});
