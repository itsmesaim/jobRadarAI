import type { Market, UserPreferences } from "../../types";
import type { ReadyGap } from "../../utils/profileCompleteness";
import { LIMITS, newRoleProblem, tooLong } from "../../utils/limits";
import { marketsError } from "../../utils/markets";
import { isUnknownCountry, needsAnswer } from "../../utils/profileCompleteness";

/** The four questions of the first-time setup, in order. Step 5 is the done screen. */
export const WIZARD_STEPS = [
  { id: "cv", title: "Upload your CV", hint: "We read it once to fill in the rest for you." },
  {
    id: "role",
    title: "Your role and level",
    hint: "This decides which jobs we search for and how we score them.",
  },
  {
    id: "countries",
    title: "Where you want to work",
    hint: "Add every country you would move to. You can switch one off later.",
  },
  {
    id: "nationality",
    title: "Your nationality",
    hint: "Background only. We ask about work rights for each country.",
  },
] as const;
export type StepId = (typeof WIZARD_STEPS)[number]["id"] | "done";

const STEP_OF_GAP: Record<string, StepId> = {
  cv: "cv",
  primary_role: "role",
  experience_level: "role",
  markets: "countries",
  nationality: "nationality",
};

/** The step that fixes a gap from the Ready rule. Every "sponsorship:<country>" is on Countries. */
export const stepForGap = (gap: ReadyGap): StepId =>
  gap.key.startsWith("sponsorship:") ? "countries" : (STEP_OF_GAP[gap.key] ?? "cv");

/** Where to start: the first step that still has something missing, or "done" when nothing is. */
export function firstStep(gaps: ReadyGap[]): StepId {
  const steps = new Set(gaps.map(stepForGap));
  return WIZARD_STEPS.find((s) => steps.has(s.id))?.id ?? "done";
}

export interface WizardForm {
  primary_role: string;
  /** Roles pasted together with the first one. */
  extra_roles?: string[];
  experience_level: UserPreferences["experience_level"] | "";
  markets: Market[];
  nationality: string;
}

/** Why a step cannot go on yet, or null. Same rules as the Ready chip. */
export function stepProblem(step: StepId, form: WizardForm, hasCv: boolean): string | null {
  switch (step) {
    case "cv":
      return hasCv ? null : "Upload your CV to continue.";
    case "role":
      if (!form.primary_role.trim()) return "Add the role you are looking for.";
      {
        const bad = newRoleProblem("Role", form.primary_role.trim());
        if (bad) return bad;
      }
      return form.experience_level ? null : "Pick your experience level.";
    case "countries": {
      if (!form.markets.some((m) => m.active && !isUnknownCountry(m)))
        return "Add a country to search.";
      const open = form.markets.find(needsAnswer);
      if (open) return `Say if you can work in ${open.country}.`;
      return marketsError(form.markets);
    }
    case "nationality":
      if (!form.nationality.trim()) return "Add your nationality.";
      return tooLong("Nationality", form.nationality.trim(), LIMITS.nationality);
    default:
      return null;
  }
}
