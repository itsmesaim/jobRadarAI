import type { CVData, UserPreferences } from "../types";

export interface MissingField {
  key: string;
  label: string;
  /** Settings tab id (SETTINGS_GROUPS) this field lives under. */
  group: "you" | "search";
}

/** Fields required for the AI to actually do its job (search gating, apply
 * pack tailoring, visa/sponsorship reasoning), used both to gate Search and
 * to show what's still missing across Settings' tabs in one place. */
export function getMissingProfileFields(
  cv: CVData | null | undefined,
  prefs: UserPreferences | undefined,
): MissingField[] {
  const missing: MissingField[] = [];
  if (!cv) missing.push({ key: "cv", label: "CV upload", group: "you" });
  if (!prefs?.primary_role?.trim()) {
    missing.push({ key: "primary_role", label: "Primary role", group: "search" });
  }
  if (!prefs?.markets?.some((m) => m.active)) {
    missing.push({ key: "markets", label: "A country to search", group: "search" });
  }
  if (!prefs?.experience_level) {
    missing.push({ key: "experience_level", label: "Experience level", group: "search" });
  }
  if (!prefs?.nationality?.trim()) {
    missing.push({ key: "nationality", label: "Nationality", group: "search" });
  }
  if (!prefs?.visa_status?.trim()) {
    missing.push({ key: "visa_status", label: "Visa status", group: "search" });
  }
  return missing;
}

export interface ReadyGap {
  key: string;
  label: string;
  /** Section of the new Settings page (pages/settings/sections.ts) that fixes it. */
  section: "profile" | "job-search" | "countries";
}

/** Work rights are asked for a real country that is switched on. Remote has none. */
export const needsAnswer = (m: { country: string; active: boolean; sponsorship: string }) =>
  m.active && m.country !== "Remote" && !m.sponsorship;

/** The NEW "Ready" rule (new Settings page only; Search gating still uses the rule above).
 *  Same as the old rule, except the free-text visa status is no longer required: every
 *  switched-on country must have its "Can you work there?" answer instead. Each reason names
 *  the country, so nobody sees a bare "1 left". */
export function getReadyGaps(
  cv: CVData | null | undefined,
  prefs: UserPreferences | undefined,
): ReadyGap[] {
  const gaps: ReadyGap[] = [];
  if (!cv) gaps.push({ key: "cv", label: "Upload your CV", section: "profile" });
  if (!prefs?.primary_role?.trim())
    gaps.push({ key: "primary_role", label: "Add your primary role", section: "job-search" });
  if (!prefs?.markets?.some((m) => m.active))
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

/** Anyone who is ready today but would not be under the new rule, with the reasons. Empty for
 *  people who are ready under both, and for people who were not ready anyway. */
export function newlyNotReady(
  cv: CVData | null | undefined,
  prefs: UserPreferences | undefined,
): ReadyGap[] {
  return getMissingProfileFields(cv, prefs).length === 0 ? getReadyGaps(cv, prefs) : [];
}
