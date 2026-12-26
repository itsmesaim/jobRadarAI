import type { UserPreferences } from "../../types";
import { NOTIFICATION_FIELDS } from "./sections/NotificationsSection";

type Field = keyof UserPreferences;

/** Which new-page section owns each saved field. A section is listed once it is ported. */
export const PORTED_FIELDS: Partial<Record<string, readonly Field[]>> = {
  notifications: NOTIFICATION_FIELDS,
};

/** Saved fields with no row on the new page yet. C2 shrinks this list to empty. The page
 *  that is shown to users stays the old one until it is empty and the owner approves. */
export const PENDING_FIELDS: readonly Field[] = [
  "markets",
  "link_linkedin",
  "link_github",
  "link_website",
  "locations_left_out",
  "switching_from",
  "switching_to",
  "primary_role",
  "secondary_roles",
  "use_salary_in_rating",
  "key_skills",
  "experience_level",
  "nationality",
  "visa_status",
  "work_authorization",
  "avoid_industries",
  "work_mode",
  "about_me",
  "about_me_from_cv",
  "showcase_projects",
  "rating_provider",
  "rating_model",
  "rating_model_request",
  "apply_pack_provider",
  "apply_pack_model",
  "apply_pack_model_request",
  "cv_parsing_provider",
  "cv_parsing_model",
  "cv_parsing_model_request",
  "calibration_notes",
  "calibration_notes_updated_at",
  "calibration_notes_source_count",
  "cv_template_preset",
  "cv_sections",
  "ats_boards",
];
