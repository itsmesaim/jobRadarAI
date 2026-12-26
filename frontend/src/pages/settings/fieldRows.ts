import type { UserPreferences } from "../../types";
import { AI_FIELDS } from "./sections/AiSection";
import { COUNTRY_FIELDS } from "./sections/CountriesSection";
import { DOCUMENT_FIELDS } from "./sections/DocumentsSection";
import { JOB_SEARCH_FIELDS } from "./sections/JobSearchSection";
import { NOTIFICATION_FIELDS } from "./sections/NotificationsSection";
import { PROFILE_FIELDS } from "./sections/ProfileSection";

type Field = keyof UserPreferences;

/** Which new-page section owns each saved field. A section is listed once it is ported. */
export const PORTED_FIELDS: Partial<Record<string, readonly Field[]>> = {
  profile: PROFILE_FIELDS,
  countries: COUNTRY_FIELDS,
  "job-search": JOB_SEARCH_FIELDS,
  documents: DOCUMENT_FIELDS,
  ai: AI_FIELDS,
  notifications: NOTIFICATION_FIELDS,
};

/** Saved fields with no row on the new page yet. Empty now: every field has a row. The page
 *  shown to users stays the old one until this is empty and the owner approves. */
export const PENDING_FIELDS: readonly Field[] = [];
