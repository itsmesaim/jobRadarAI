import { describe, expect, it } from "vitest";
import type { Market } from "../../types";
import { firstStep, stepForGap, stepProblem, type WizardForm } from "./steps";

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
const gap = (key: string) => ({ key, label: key, section: "countries" as const });
const form = (over: Partial<WizardForm> = {}): WizardForm => ({
  primary_role: "Dev",
  experience_level: "mid",
  markets: [card("Ireland", { sponsorship: "needed" })],
  nationality: "Irish",
  ...over,
});

describe("where the wizard starts", () => {
  it("maps each gap to its step, every country question to Countries", () => {
    expect(stepForGap(gap("cv"))).toBe("cv");
    expect(stepForGap(gap("primary_role"))).toBe("role");
    expect(stepForGap(gap("experience_level"))).toBe("role");
    expect(stepForGap(gap("markets"))).toBe("countries");
    expect(stepForGap(gap("sponsorship:Germany"))).toBe("countries");
    expect(stepForGap(gap("nationality"))).toBe("nationality");
  });
  it("starts at the first step with something missing, in step order", () => {
    expect(firstStep([gap("nationality"), gap("sponsorship:Germany")])).toBe("countries");
    expect(firstStep([gap("nationality"), gap("cv")])).toBe("cv");
  });
  it("is done when nothing is missing", () => expect(firstStep([])).toBe("done"));
});

describe("what each step needs", () => {
  it("cv", () => {
    expect(stepProblem("cv", form(), false)).toMatch(/Upload your CV/);
    expect(stepProblem("cv", form(), true)).toBeNull();
  });
  it("role needs a role and a level", () => {
    expect(stepProblem("role", form({ primary_role: " " }), true)).toMatch(/role/);
    expect(stepProblem("role", form({ experience_level: "" }), true)).toMatch(/level/);
    expect(stepProblem("role", form(), true)).toBeNull();
  });
  it("countries needs one switched on, and every one answered except Remote", () => {
    expect(stepProblem("countries", form({ markets: [] }), true)).toMatch(/Add a country/);
    expect(stepProblem("countries", form({ markets: [card("Germany")] }), true)).toBe(
      "Say if you can work in Germany.",
    );
    expect(stepProblem("countries", form({ markets: [card("Remote")] }), true)).toBeNull();
    expect(
      stepProblem(
        "countries",
        form({
          markets: [card("Ireland", { sponsorship: "needed" }), card("France", { active: false })],
        }),
        true,
      ),
    ).toBeNull();
  });
  it("a saved card that is not a country is ignored", () => {
    expect(stepProblem("countries", form({ markets: [card("Panvel")] }), true)).toMatch(
      /Add a country/,
    );
    expect(
      stepProblem(
        "countries",
        form({ markets: [card("Panvel"), card("Ireland", { sponsorship: "needed" })] }),
        true,
      ),
    ).toBeNull();
  });
  it("nationality", () => {
    expect(stepProblem("nationality", form({ nationality: "" }), true)).toMatch(/nationality/);
    expect(stepProblem("nationality", form(), true)).toBeNull();
  });
});
