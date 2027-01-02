export interface User {
  id: string;
  name: string;
  email: string;
  created_at: string;
  isAdmin?: boolean;
  adminBasePath?: string | null;
  mfaEnabled?: boolean;
  mfaRequired?: boolean;
  usage?: {
    searches_used: number;
    ratings_used: number;
    search_limit: number;
    rating_limit: number;
    is_admin: boolean;
    [key: string]: any;
  };
}

export interface Job {
  id: string;
  title: string;
  url: string;
  snippet: string;
  crawled_at: string;
  posted_at?: string; // posted_at_actual, falling back to crawled_at
  posted_at_actual?: string; // true posting date from source, if it gave one
  rated_at?: string; // when this job was last rated for the current user
  rating_in_progress?: boolean; // a background worker is rating this job right now
  short_preview?: boolean; // only a teaser stored; the user can paste the full text
  needs_full_text?: boolean; // too little text to judge, or only a preview; only on GET /jobs/{id}
  not_english?: boolean; // the post is in another language; only on GET /jobs/{id}
  insufficient_info?: boolean; // judged: the post says too little for a score (score is null)
  rated_by_model?: string | null; // "<provider>:<model>", or an "auto" label for the no-LLM cheap path
  source:
    | "tavily"
    | "manual"
    | "jooble"
    | "adzuna"
    | "jobsapi-indeed"
    | "jsearch"
    | "jobsapi-linkedin"
    | "greenhouse"
    | "lever"
    | "ashby";
  score: number | null;
  matched_strengths: string[];
  gaps: string[];
  verdict: string;
  work_rights_note?: string;
  auto_reject: boolean;
  status: JobStatus;
  status_at?: string | null;
  age_days?: number; // from the posted date, else the date we added it
  age_basis?: "posted" | "added";
  age_bucket?: "fresh" | "aging" | "old"; // aging = "Old" tag, old = Old jobs view
  needs_followup?: boolean; // no status change for the follow-up period
  full_text?: string;
  company?: string;
  location?: string;
  salary_text?: string;
  salary_min?: number;
  salary_max?: number;
  past_rejection_reason?: string; // only present on GET /jobs/{id}, not list responses
  past_rejection_title?: string;
  apply_pack_ready?: boolean;
  apply_pack_in_progress?: boolean;
  closes_at?: string | null; // closing date parsed from the listing
  score_outdated?: boolean; // scored with a CV the user has replaced since
  years_asked?: number | null; // more experience than the user's level asks for
  listing_closed?: boolean; // the user's "Build CV" liveness check found it closed
  cv_generated_at?: string; // only present on GET /jobs/apply-packs
  apply_pack_ats?: ApplyPackAts | null;
}

/** ATS summary returned when an apply pack finishes (SSE done + job detail). */
export type KeywordCoverageResult = {
  total: number;
  in_cv: string[];
  in_letter: string[];
  cv_pct: number | null;
  letter_pct: number | null;
  combined_pct: number | null;
  draft_pct?: number | null;
  missed_but_in_master: string[];
  true_gaps: string[];
};

export type BulletReviewResult = {
  summary: { total: number; verbatim: number; reworded: number; flagged: number };
  bullets: {
    company: string;
    text: string;
    source: string | null;
    status: "verbatim" | "reworded" | "unsourced";
    flags: string[];
    jd_terms: string[];
    jd_terms_gained: string[];
  }[];
};

export type ApplyPackAts = {
  bullet_review?: BulletReviewResult | null;
  alignment_pct: number;
  coverage?: KeywordCoverageResult | null;
  matched: string[];
  missing: string[];
  fixes: string[];
  unaudited?: boolean;
  user_questions?: string[];
  /** What to read before sending: unchecked claims, letter faults. */
  warnings?: string[];
  /** Private notes for the candidate, never part of the letter. */
  gaps_and_prep?: string[];
  /** Set when humanizer was skipped: "integrity" | "timeout" */
  humanizer_fallback?: "integrity" | "timeout" | string | null;
};

export type MasterCvProposal =
  | { kind: "project"; name: string; description?: string; technologies?: string[] }
  | {
      kind: "experience";
      title: string;
      company?: string;
      start?: string;
      end?: string;
      bullets?: string[];
    }
  | { kind: "skill"; category?: string; items: string[] }
  | { kind: "fact"; skill: string; context: string };

export type JobStatus =
  "NEW" | "SAVED" | "APPLIED" | "INTERVIEWING" | "OFFER" | "REJECTED" | "FOLLOWUP" | "HALF_APPLIED";

export type JobRatingFilter = "all" | "rated" | "unrated";

export interface JobsResponse {
  jobs: Job[];
  page: number;
  limit: number;
  total: number;
  pages: number;
  account_total?: number;
  old_total?: number; // jobs in Old jobs
  filtered_total?: number;
  old_new?: number; // of those, found since you last opened Old jobs
}
export interface WorkMode {
  remote: boolean;
  hybrid: boolean;
  onsite: boolean;
}

export interface Market {
  country: string;
  cities: string[];
  active: boolean;
  sponsorship: "" | "not_needed" | "needed" | "complicated";
  visa_type: string;
  salary_amount: number | null;
  salary_currency: string;
  salary_period: "" | "year" | "month";
}

export interface UserPreferences {
  markets: Market[];
  /** Printed on the CV header. Empty hides it. */
  link_linkedin: string;
  link_github: string;
  link_website: string;
  /** Printed at the top of the CV. The name is the account's name too. */
  name?: string;
  cv_location?: string;
  /** Old locations that did not fit on the cards. Read only. */
  locations_left_out?: string[];
  switching_from: string;
  switching_to: string;
  primary_role: string;
  secondary_roles: string[];
  /** Days. Untouched jobs get an Old tag, then move to Old jobs; replies are chased. */
  job_tag_days?: number;
  job_old_days?: number;
  followup_days?: number;
  saved_followup_days?: number;
  use_salary_in_rating?: boolean;
  auto_score?: boolean;
  key_skills: string[];
  experience_level: "intern" | "graduate" | "junior" | "mid" | "senior";
  nationality: string;
  visa_status: string;
  work_authorization: string;
  avoid_industries: string[];
  work_mode: WorkMode;
  about_me: string;
  about_me_from_cv: string;
  showcase_projects: string[];
  email_reminders_enabled: boolean;
  reminder_hours: number[];
  timezone: string;
  rating_provider: string;
  rating_model: string;
  rating_model_request?: { model: string; note: string; requested_at: string } | null;
  apply_pack_provider: string;
  apply_pack_model: string;
  apply_pack_model_request?: { model: string; note: string; requested_at: string } | null;
  cv_parsing_provider: string;
  cv_parsing_model: string;
  cv_parsing_model_request?: { model: string; note: string; requested_at: string } | null;
  calibration_notes: string;
  calibration_notes_updated_at: string | null;
  calibration_notes_source_count: number;
  /** classic | compact | technical */
  cv_template_preset: string;
  /** Section visibility + optional order for tailored CV PDF */
  cv_sections: {
    summary?: boolean;
    skills?: boolean;
    experience?: boolean;
    projects?: boolean;
    education?: boolean;
    certifications?: boolean;
    languages?: boolean;
    other_sections?: boolean;
    order?: string[];
  };
  /** Company ATS boards: careers URLs or greenhouse:slug / ashby:slug / lever:slug */
  ats_boards: string[];
}

export type ModelPurpose = "rating" | "job_chat" | "apply_pack" | "cv_parsing";
export type AiProviderStatus = {
  provider: string;
  has_key: boolean;
  enabled: boolean;
  note?: string;
  note_default?: string;
  min_interval_ms?: number;
};

export interface AiModelCatalogEntry {
  id: string;
  provider: string;
  model: string;
  label: string;
  purpose: ModelPurpose;
  est_credits?: number | null;
  data_note?: string;
  price?: {
    priced: boolean;
    input_per_m?: number;
    output_per_m?: number;
    cached_input_per_m?: number | null;
  };
  active: boolean;
  is_default: boolean;
  is_backup?: boolean;
}

export interface CVData {
  filename: string;
  uploaded_at: string;
  structured: {
    /** What did not match the CV text, for the user to check. */
    parse_warnings?: string[];
    name: string;
    email: string;
    summary: string;
    skills: string[];
    experience: Array<{
      title: string;
      company: string;
      start: string;
      end: string;
      bullets: string[];
    }>;
    projects: Array<{
      name: string;
      description: string;
      tech: string[];
      url: string | null;
    }>;
    education: Array<{
      degree: string;
      institution: string;
      start: string;
      end: string;
      grade: string | null;
    }>;
    /** Publications, awards and so on: sections without a field above. */
    other_sections?: { title: string; items: string[] }[];
    parsed_by_model?: string | null;
  };
}

export interface DataStoredItem {
  key: string;
  label: string;
  stored: boolean;
}

export interface DataSummary {
  roast: string;
  legal_note: string;
  account: {
    name: string;
    email: string;
    created_at: string;
  };
  cv: {
    filename: string;
    uploaded_at: string;
    skills_count: number;
    experience_count: number;
    projects_count: number;
    education_count: number;
    has_raw_text: boolean;
  } | null;
  preferences: {
    has_preferences: boolean;
    locations_count: number;
    skills_count: number;
    about_me_chars: number;
    has_work_authorization: boolean;
  };
  skill_overrides_count: number;
  jobs: {
    total: number;
    rated: number;
    manual: number;
    /** As the Jobs page counts them. The rest of the total is `hidden`. */
    listed: number;
    hidden: number;
  };
  usage: {
    searches_used: number;
    ratings_used: number;
  };
  third_party_services: string[];
  stored_items: DataStoredItem[];
}

export interface Props {
  job: Job;
  onStatusChange?: () => void;
  onHidden?: () => void;
}

export interface PackReviewItem {
  id: string;
  where: string;
  kind: "summary" | "letter" | "bullet";
  text: string;
  sources: { from: "cv" | "job" | "about" | "note"; text: string }[];
  /** It rests on the user's note, not on the CV, and the user has not confirmed it yet. */
  confirm?: boolean;
  state: "pending" | "accepted" | "edited" | "removed";
}

export interface PackReviewData {
  items: PackReviewItem[];
  pending: number;
  /** Lines with a `confirm` still to confirm: the review opens until this is 0. */
  unconfirmed?: number;
  letter_words: number;
  has_opening: boolean;
  /** Downloaded from the review before: later downloads skip the screen. */
  seen?: boolean;
}

export type PackReviewAction = "accept" | "edit" | "remove";

/** JSearch (OpenWeb Ninja) usage for the admin. Requests per month. */
export interface SearchUsage {
  month: string;
  month_reset: string;
  key_set: boolean;
  requests_used: number;
  requests_failed: number;
  free_used: number;
  free_cap: number;
  free_left: number;
  paid_used: number;
  spend_usd: number;
  total_cap: number;
  allow_paid: boolean;
  per_user_daily_limit: number;
  warn_at: number;
  warning: boolean;
  days_left: number;
  per_day_allowance: number;
  run_out_date: string | null;
  needed_per_month: Record<string, number>;
}

export interface SearchRequestRow {
  id: string;
  at: string;
  user_id: string;
  user_email: string;
  location: string;
  query: string;
  trigger: "scheduled" | "manual";
  ok: boolean;
  status: number | null;
  jobs_returned: number;
  jobs_new: number;
  tier: "free" | "paid" | "cache";
  cost_usd: number;
}

export interface CalibrationFeedback {
  job_id: string;
  title: string;
  company: string;
  direction: "" | "agreed" | "high" | "low" | "disputed";
  comment: string;
  stars: number | null;
  created_at: string | null;
}

export interface Calibration {
  feedback: CalibrationFeedback[];
  rules: string[];
  min_feedback: number;
  updated_at: string | null;
}
