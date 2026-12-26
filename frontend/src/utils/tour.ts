/** First-run walk through: upload a CV, then each part of Settings in turn. */

/** null: never shown. "sent": told to upload. number: current step. "done": finished or skipped. */
export type TourStage = null | "sent" | "done" | number;

export interface TourStep {
  group: "profile" | "documents" | "job-search" | "countries";
  target: string; // data-tour on the Settings row
  title: string;
  why: string;
}

export const TOUR_STEPS: TourStep[] = [
  {
    group: "documents",
    target: "flagship",
    title: "Flagship work",
    why: "Pick the projects and jobs you are proudest of, best first. Your tailored CV leads with them, so employers see your strongest work at the top.",
  },
  {
    group: "profile",
    target: "notes",
    title: "Your notes",
    why: "Tell us what your CV does not say: what you want next, what you will not do, anything a recruiter should know. Scores and CVs use it.",
  },
  {
    group: "profile",
    target: "links",
    title: "Links on your CV",
    why: "Check your LinkedIn, GitHub and portfolio. Leave one empty and it is not printed.",
  },
  {
    group: "job-search",
    target: "role",
    title: "The job you want",
    why: "We search for these titles. If you are changing field, put the job you want, not the one you have.",
  },
  {
    group: "job-search",
    target: "level",
    title: "Your level",
    why: "This keeps jobs that are far too senior or too junior out of your best matches.",
  },
  {
    group: "countries",
    target: "markets",
    title: "Where, pay and visa",
    why: "Add a card for each country: cities, the pay you expect there, and whether you need visa sponsorship. Each country is its own row: press Edit, then Save.",
  },
];

export function tourView(
  stage: TourStage,
  hasCv: boolean | undefined,
  path: string,
): "upload" | "offer" | "step" | null {
  if (stage === "done" || hasCv === undefined) return null;
  if (typeof stage === "number")
    return path === "/settings" && stage < TOUR_STEPS.length ? "step" : null;
  if (hasCv) return "offer";
  return stage === null && path !== "/settings" ? "upload" : null;
}
