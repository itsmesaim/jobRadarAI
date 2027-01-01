import type { UserPreferences } from "../../types";
import { DEFAULT_PREFS } from "../../utils/defaultPrefs";

// tsconfig targets ES2020, which predates Intl.supportedValuesOf's types.
const supportedValuesOf = (Intl as unknown as { supportedValuesOf?: (key: string) => string[] })
  .supportedValuesOf;
export const TIMEZONE_OPTIONS: string[] = supportedValuesOf
  ? supportedValuesOf("timeZone")
  : [DEFAULT_PREFS.timezone];

export const REMINDER_HOUR_OPTIONS: { hour: number; label: string }[] = [
  { hour: 6, label: "6am" },
  { hour: 9, label: "9am" },
  { hour: 12, label: "12pm" },
  { hour: 14, label: "2pm" },
  { hour: 17, label: "5pm" },
  { hour: 19, label: "7pm" },
  { hour: 21, label: "9pm" },
];
export const DEFAULT_REMINDER_HOURS_LABEL = "9am, 2pm, 7pm";

export const CV_TEMPLATE_PRESETS: { id: string; label: string; hint: string }[] = [
  { id: "slate", label: "Slate", hint: "Clean sans-serif, slate accent (default)" },
  { id: "classic", label: "Classic", hint: "Serif, balanced spacing" },
  { id: "compact", label: "Compact", hint: "Tighter margins, 1-page bias" },
  { id: "technical", label: "Technical", hint: "Skills-forward section order" },
];

export const CV_SECTION_KEYS: {
  id:
    | "summary"
    | "skills"
    | "experience"
    | "projects"
    | "education"
    | "certifications"
    | "languages"
    | "other_sections";
  label: string;
}[] = [
  { id: "summary", label: "Summary" },
  { id: "skills", label: "Skills" },
  { id: "experience", label: "Experience" },
  { id: "projects", label: "Projects" },
  { id: "education", label: "Education" },
  { id: "certifications", label: "Certifications" },
  { id: "languages", label: "Languages" },
  { id: "other_sections", label: "Other sections" },
];

export const EXPERIENCE_LEVELS: {
  value: UserPreferences["experience_level"];
  label: string;
  hint: string;
}[] = [
  { value: "intern", label: "Intern", hint: "Placements" },
  { value: "graduate", label: "Graduate", hint: "Just finished" },
  { value: "junior", label: "Junior", hint: "0-2 years" },
  { value: "mid", label: "Mid-level", hint: "2-5 years" },
  { value: "senior", label: "Senior", hint: "5+ years" },
];

export const CV_UPLOAD_MESSAGES = [
  "Uploading your CV...",
  "Reading your CV...",
  "Picking out your skills, projects and experience...",
  "Still working. Longer CVs take more time.",
];

export const AUTOFILL_LABELS: Record<string, string> = {
  primary_role: "your role",
  markets: "countries",
  key_skills: "key skills",
  about_me_from_cv: "CV summary",
};

export const DEFAULT_MODEL_VALUE = "__default__";
