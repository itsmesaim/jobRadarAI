import { knownCountry } from "./markets";
import type { CVData, UserPreferences } from "../types";

export interface ReadyGap {
  key: string;
  label: string;
  /** Section of the new Settings page (pages/settings/sections.ts) that fixes it. */
  section: "profile" | "job-search" | "countries";
}

/** A saved card about something that is not a country ("Panvel"). It never blocks the user. */
export const isUnknownCountry = (m: { country: string }) => !knownCountry(m.country);

/** Work rights are asked for a real country that is switched on. Remote has none. */
export const needsAnswer = (m: { country: string; active: boolean; sponsorship: string }) =>
  m.active && m.country !== "Remote" && !isUnknownCountry(m) && !m.sponsorship;

/** The Ready rule, used by Search gating, the setup wizard and the Ready chip. A CV, a role, a
 *  level, a nationality, a switched-on country, and for every switched-on country (not Remote)
 *  its "Can you work there?" answer. The free-text visa status is not required. Each reason names
 *  the country, so nobody sees a bare "1 left". */
export function getReadyGaps(
  cv: CVData | null | undefined,
  prefs: UserPreferences | undefined,
): ReadyGap[] {
  const gaps: ReadyGap[] = [];
  if (!cv) gaps.push({ key: "cv", label: "Upload your CV", section: "profile" });
  if (!prefs?.primary_role?.trim())
    gaps.push({ key: "primary_role", label: "Add your primary role", section: "job-search" });
  if (!prefs?.markets?.some((m) => m.active && !isUnknownCountry(m)))
    gaps.push({ key: "markets", label: "Add a country to search", section: "countries" });
  if (!prefs?.experience_level)
    gaps.push({
      key: "experience_level",
      label: "Pick your experience level",
      section: "job-search",
    });
  if (!prefs?.nationality?.trim())
    gaps.push({ key: "nationality", label: "Add your nationality", section: "countries" });
  for (const m of prefs?.markets ?? [])
    if (needsAnswer(m))
      gaps.push({
        key: `sponsorship:${m.country}`,
        label: `Say if you can work in ${m.country}`,
        section: "countries",
      });
  return gaps;
}
