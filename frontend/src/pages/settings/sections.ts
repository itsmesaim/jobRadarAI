/** The seven Settings sections, and how the old ?group= ids map onto them. */
export const SETTINGS_SECTIONS = [
  { id: "profile", label: "Profile", blurb: "CV, links, notes" },
  { id: "job-search", label: "Job search", blurb: "Roles, skills, work mode" },
  { id: "countries", label: "Countries and work rights", blurb: "Where you work, sponsorship" },
  { id: "documents", label: "CV and documents", blurb: "Template, layout, flagship work" },
  { id: "ai", label: "AI and credits", blurb: "Credits, models" },
  { id: "notifications", label: "Notifications", blurb: "Reminders, timezone" },
  { id: "account", label: "Account", blurb: "Password, two-step, data" },
] as const;

export type SectionId = (typeof SETTINGS_SECTIONS)[number]["id"];

/** Old group ids (links, the setup tour and the two-step nudge use them). */
export const LEGACY_GROUP_IDS: Record<string, SectionId> = {
  you: "profile",
  search: "job-search",
  ai: "ai",
  notifications: "notifications",
  account: "account",
  help: "account",
  data: "account",
};

/** A ?group= or ?section= value to a section id, or null when it names none. */
export function resolveSection(value: string | null | undefined): SectionId | null {
  if (!value) return null;
  const direct = SETTINGS_SECTIONS.find((s) => s.id === value);
  return direct ? direct.id : (LEGACY_GROUP_IDS[value] ?? null);
}
