/** First-run walk through: upload a CV, then each part of Settings in turn. */

/** null: never shown. "sent": told to upload. number: current step. "done": finished or skipped. */
export type TourStage = null | "sent" | "done" | number;

export interface TourStep {
  group: "you" | "search";
  target: string; // data-tour on the Settings card
  title: string;
  why: string;
}

export const TOUR_STEPS: TourStep[] = [
  {
    group: "you",
    target: "flagship",
    title: "Flagship work",
    why: "Pick the projects and jobs you are proudest of, best first. Your tailored CV leads with them, so employers see your strongest work at the top.",
  },
  {
    group: "you",
    target: "notes",
    title: "Your notes",
    why: "Tell us what your CV does not say: what you want next, what you will not do, anything a recruiter should know. Scores and CVs use it.",
  },
  {
    group: "you",
    target: "links",
    title: "Links on your CV",
    why: "Check your LinkedIn, GitHub and portfolio. Leave one empty and it is not printed.",
  },
  {
    group: "search",
    target: "role",
    title: "The job you want",
    why: "We search for these titles. If you are changing field, put the job you want, not the one you have.",
  },
  {
    group: "search",
    target: "level",
    title: "Your level",
    why: "This keeps jobs that are far too senior or too junior out of your best matches.",
  },
  {
    group: "search",
    target: "markets",
    title: "Where, pay and visa",
    why: "Add a card for each country: cities, the pay you expect there, and whether you need visa sponsorship. Press Save when you finish.",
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
