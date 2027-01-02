import api, {
  detailText,
  deadline,
  WORK_TIMEOUT,
  buildUrl,
  authHeaders,
  type ApiError,
} from "./client";
import { tellOtherTabs } from "../utils/otherTabs";
import type {
  SearchRequestRow,
  SearchUsage,
  Job,
  JobsResponse,
  JobRatingFilter,
  JobStatus,
  UserPreferences,
  CVData,
  AiModelCatalogEntry,
  ModelPurpose,
  MasterCvProposal,
  PackReviewAction,
  PackReviewData,
  Calibration,
} from "../types";

export const authApi = {
  register: async (name: string, email: string, password: string) => {
    const res = await api.post("/auth/register", {
      name,
      email,
      password,
      timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    });
    return res.data as { access_token: string };
  },
  login: async (email: string, password: string) => {
    const res = await api.post("/auth/login", { email, password });
    return res.data as { access_token: string; mfa_required?: boolean; mfa_token?: string | null };
  },
  mfaVerify: async (mfa_token: string, code: string) => {
    const res = await api.post("/auth/mfa/verify", { mfa_token, code });
    return res.data as { access_token: string };
  },
  mfaStatus: async () => {
    const res = await api.get("/auth/mfa/status");
    return res.data as {
      enabled: boolean;
      recovery_left: number;
      required: boolean;
      available: boolean;
    };
  },
  mfaSetupStart: async () => {
    const res = await api.post("/auth/mfa/setup/start");
    return res.data as { secret: string; otpauth_uri: string; qr_svg: string };
  },
  mfaSetupConfirm: async (code: string) => {
    const res = await api.post("/auth/mfa/setup/confirm", { code });
    return res.data as { recovery_codes: string[]; access_token: string };
  },
  mfaDisable: async (password: string, code: string) => {
    const res = await api.post("/auth/mfa/disable", { password, code });
    return res.data as { access_token: string };
  },
  mfaRegenerate: async (code: string) => {
    const res = await api.post("/auth/mfa/recovery/regenerate", { code });
    return res.data as { recovery_codes: string[] };
  },
  me: async () => {
    const res = await api.get("/auth/me");
    return res.data;
  },
  forgotPassword: async (email: string) => {
    const res = await api.post("/auth/forgot-password", { email });
    return res.data as { message: string };
  },
  resetPassword: async (token: string, new_password: string) => {
    const res = await api.post("/auth/reset-password", { token, new_password });
    return res.data as { message: string };
  },
  changePassword: async (current_password: string, new_password: string) => {
    const res = await api.post("/auth/change-password", {
      current_password,
      new_password,
    });
    return res.data as { message: string };
  },
};

/** Fetches a Bearer-token-protected file and triggers a browser download, since a plain
 * <a href> can't carry an Authorization header. Returns response headers the caller might
 * care about (e.g. the CV endpoint's page-overflow flag). */
async function downloadFile(
  url: string,
  filenameFallback: string,
): Promise<{ overflow: boolean; warnings: string[]; leftOut: string[] }> {
  const limit = deadline(WORK_TIMEOUT);
  const res = await fetch(buildUrl(url), {
    headers: authHeaders(),
    signal: limit.signal,
  }).catch((e) => {
    throw limit.error(e);
  });
  limit.stop();
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const data = await res.json();
      detail = detailText(data?.detail) || detail;
    } catch {
      /* body wasn't JSON, keep statusText */
    }
    const err = new Error(detail) as ApiError;
    err.response = { status: res.status, data: { detail } };
    throw err;
  }
  const overflow = res.headers.get("X-Apply-Pack-Overflow") === "true";
  const warnRaw = res.headers.get("X-Apply-Pack-Warnings") || "";
  const PDF_WARN_LABELS: Record<string, string> = {
    custom_template_skipped:
      "Your own .tex template was not used (it has a command we block). See Settings.",
    extras_not_in_template:
      "Your own .tex template has no place for your certifications, languages or other sections, so they are not on this CV.",
    pdf_missing: "PDF missing",
    page_overflow: "Your CV is longer than one page. No lines were left out.",
    pdftotext_failed: "Could not extract PDF text",
    empty_extract: "PDF text extract nearly empty",
    em_dash: "Em dash found in PDF text",
    ligature: "Ligature glyphs in PDF extract",
    replacement_chars: "Font/encoding damage in PDF",
    bare_pipe: "Bare pipe in LaTeX (use textbar)",
    type3_font: "PDF uses a font that parsers read badly",
    reading_order: "PDF text does not read in order",
    contact_missing: "Contact details are not plain text in the PDF",
    page2_mid_bullet: "Page 2 starts in the middle of a bullet",
    no_widow_control: "Template has no widow/orphan control",
    unescaped_special: "Unescaped & # _ or % in the LaTeX source",
  };
  const warnings = warnRaw
    .split(",")
    .map((w) => w.trim())
    .filter(Boolean)
    .map((code) => PDF_WARN_LABELS[code] || code);
  let leftOut: string[] = [];
  try {
    leftOut = JSON.parse(decodeURIComponent(res.headers.get("X-Apply-Pack-Left-Out") || "[]"));
  } catch {
    /* an unreadable list must not stop the download */
  }
  const disposition = res.headers.get("Content-Disposition") || "";
  const filename = /filename="([^"]+)"/.exec(disposition)?.[1] || filenameFallback;
  const blob = await res.blob();
  const blobUrl = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = blobUrl;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(blobUrl);
  return { overflow, warnings, leftOut };
}

export const jobsApi = {
  list: async (params?: {
    score_min?: number;
    score_max?: number;
    rating?: JobRatingFilter;
    status?: string;
    source?: string;
    q?: string;
    page?: number;
    limit?: number;
    kanban?: boolean;
    exclude_terminal?: boolean;
    job_id?: string;
    sort?: "score" | "newest";
    age?: "active" | "old" | "all" | "filtered";
  }) => {
    const res = await api.get("/jobs", { params });
    return res.data as JobsResponse;
  },
  markOldSeen: async () => {
    await api.post("/jobs/old/seen");
  },

  getChat: async (id: string) => {
    const res = await api.get(`/jobs/${id}/chat`);
    return res.data as {
      messages: {
        role: string;
        content: string;
        at?: string;
        refuse?: boolean;
        answers?: string[];
        grounding?: "passed" | "warning" | "unchecked";
        unsupported_claims?: string[];
      }[];
    };
  },
  postChat: async (id: string, message: string) => {
    const res = await api.post(`/jobs/${id}/chat`, { message });
    return res.data as {
      reply: string;
      refuse: boolean;
      answers: string[];
      action?: string;
      proposal?: MasterCvProposal;
      source?: string;
      credits_used?: number;
      messages: {
        role: string;
        content: string;
        at?: string;
        refuse?: boolean;
        answers?: string[];
        grounding?: "passed" | "warning" | "unchecked";
        unsupported_claims?: string[];
      }[];
    };
  },
  listingStatus: async (id: string) => {
    const res = await api.get(`/jobs/${id}/listing-status`);
    return res.data as { status: "open" | "closed" | "unknown" };
  },
  stillOpen: async (id: string) => {
    const res = await api.post(`/jobs/${id}/still-open`);
    return res.data as { status: "open" };
  },
  get: async (id: string) => {
    const res = await api.get(`/jobs/${id}`);
    return res.data as Job;
  },

  listApplyPacks: async (params?: { page?: number; limit?: number }) => {
    const res = await api.get("/jobs/apply-packs", { params });
    return res.data as { jobs: Job[]; page: number; limit: number; total: number };
  },

  // auto: the after-search run, which scores only the best few; the button runs it for all.
  rateAll: async (opts?: { auto?: boolean }) => {
    const res = await api.post("/jobs/rate-all", null, {
      params: opts?.auto ? { auto: true } : undefined,
    });
    return res.data;
  },

  // Self-serve: re-rates jobs the user has tracked in their Kanban pipeline
  // (status != NEW), even if already scored. Costs normal rating quota.
  rateAllSaved: async () => {
    const res = await api.post("/jobs/rate-all?scope=saved");
    return res.data;
  },
  rerateQuote: async () => {
    const res = await api.get("/jobs/rate-all/quote", { params: { scope: "saved" } });
    return res.data as { jobs: number; credits: number | null };
  },

  // Admin-only: re-rates EVERY job for the account regardless of status or
  // existing score, use after a rating-prompt fix. Backend rejects this
  // for non-admins.
  rateAllForce: async () => {
    const res = await api.post("/jobs/rate-all?scope=all");
    return res.data;
  },

  rateOne: async (id: string) => {
    const res = await api.post(`/jobs/${id}/rate`);
    return res.data as {
      score: number | null;
      verdict: string;
      matched_strengths: string[];
      gaps: string[];
      auto_reject: boolean;
      structural_mismatch?: boolean;
      work_rights_note?: string;
      tailoring_tips?: string[];
      rated_at: string;
      rated_by_model?: string | null;
    };
  },

  submitRatingFeedback: async (id: string, comment: string, stars?: number) => {
    const res = await api.post(`/jobs/${id}/rating-feedback`, { comment, stars });
    return res.data as { message: string };
  },

  addManual: async (payload: {
    title: string;
    company: string;
    url?: string;
    jd_text: string;
    location?: string;
    salary_text?: string;
    guess_text?: string;
  }) => {
    const res = await api.post("/jobs/manual", payload);
    return res.data;
  },

  parseText: async (text: string) => {
    const res = await api.post("/jobs/parse-text", { text });
    return res.data as {
      title: string;
      company: string;
      location: string;
      salary_text: string;
      visa: "" | "offered" | "not_offered";
      source: "rules" | "llm";
    };
  },

  fetchUrl: async (url: string) => {
    const res = await api.post("/jobs/fetch-url", { url });
    return res.data as {
      title: string;
      company: string;
      location: string;
      salary_text: string;
      visa: "" | "offered" | "not_offered";
      page_title: string;
      guess_text: string;
      unread: string[];
      text: string;
      truncated?: boolean;
    };
  },

  updateStatus: async (id: string, status: JobStatus, reason?: string | null) => {
    const res = await api.patch(`/jobs/${id}/status`, { status, reason });
    return res.data;
  },

  pasteDescription: async (id: string, jd_text: string) => {
    const res = await api.post(`/jobs/${id}/description`, { jd_text });
    return res.data;
  },

  getBrief: async (id: string) => {
    const res = await api.get(`/jobs/${id}/brief`);
    return res.data as { brief: string };
  },

  /** Streams apply-pack generation over SSE, calling onStage as each real step starts.
   * A previously generated pack for this job/CV/rating is served back instantly (no
   * quota/token cost) unless `regenerate` is set. */
  streamApplyPack: async (
    id: string,
    onStage: (event: { stage: string; messages: string[] }) => void,
    regenerate = false,
    part: "all" | "cv" | "cover" = "all",
    note = "",
    confirmLowScore = false,
  ): Promise<{
    pack: string;
    credits_used?: number;
    apply_packs_remaining: number;
    ats: {
      alignment_pct: number;
      coverage?: import("../types").KeywordCoverageResult | null;
      bullet_review?: import("../types").BulletReviewResult | null;
      matched: string[];
      missing: string[];
      fixes: string[];
      unaudited?: boolean;
      user_questions?: string[];
      warnings?: string[];
      humanizer_fallback?: string | null;
    } | null;
    cached: boolean;
  }> => {
    const qs = new URLSearchParams();
    if (regenerate) qs.set("regenerate", "true");
    if (part !== "all") qs.set("part", part);
    if (note.trim()) qs.set("note", note.trim().slice(0, 400));
    if (confirmLowScore) qs.set("confirm_low_score", "true");
    const q = qs.toString();
    // A pack takes minutes, so the limit is on silence: every chunk restarts it.
    const limit = deadline(300_000);
    const res = await fetch(buildUrl(`/jobs/${id}/apply-pack${q ? `?${q}` : ""}`), {
      headers: authHeaders(),
      signal: limit.signal,
    }).catch((e) => {
      throw limit.error(e);
    });

    if (!res.ok || !res.body) {
      limit.stop();
      let detail = res.statusText;
      try {
        const data = await res.json();
        detail = detailText(data?.detail) || detail;
      } catch {
        /* body wasn't JSON, keep statusText */
      }
      const err = new Error(detail) as ApiError;
      err.response = { status: res.status, data: { detail } };
      throw err;
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let result: {
      pack: string;
      credits_used?: number;
      apply_packs_remaining: number;
      ats: {
        alignment_pct: number;
        matched: string[];
        missing: string[];
        fixes: string[];
        unaudited?: boolean;
        user_questions?: string[];
        warnings?: string[];
        humanizer_fallback?: string | null;
      } | null;
      cached: boolean;
    } | null = null;
    let errorDetail: string | null = null;

    const consume = (chunk: string) => {
      buffer += chunk;
      let sepIndex: number;
      while ((sepIndex = buffer.indexOf("\n\n")) !== -1) {
        const frame = buffer.slice(0, sepIndex);
        buffer = buffer.slice(sepIndex + 2);
        const eventMatch = /^event: (.+)$/m.exec(frame);
        const dataMatch = /^data: (.+)$/m.exec(frame);
        if (!eventMatch || !dataMatch) continue;
        const data = JSON.parse(dataMatch[1]);
        if (eventMatch[1] === "stage") onStage(data);
        else if (eventMatch[1] === "done") result = data;
        else if (eventMatch[1] === "error") errorDetail = data.detail;
      }
    };

    while (true) {
      const { done, value } = await reader.read().catch((e) => {
        throw limit.error(e);
      });
      limit.push();
      if (done) {
        limit.stop();
        consume(decoder.decode());
        if (buffer.trim()) consume("\n\n");
        break;
      }
      consume(decoder.decode(value, { stream: true }));
    }

    if (errorDetail) {
      const err = new Error(errorDetail) as ApiError;
      err.response = { status: 400, data: { detail: errorDetail } };
      throw err;
    }
    if (!result) throw new Error("Apply pack stream ended unexpectedly");
    tellOtherTabs(); // a GET, but it saved a new pack
    return result;
  },

  getPackReview: async (id: string) => {
    const res = await api.get(`/jobs/${id}/apply-pack/review`);
    return res.data as PackReviewData;
  },

  markPackReviewSeen: async (id: string) => {
    await api.post(`/jobs/${id}/apply-pack/review/seen`);
  },

  updatePackReview: async (id: string, itemId: string, action: PackReviewAction, text = "") => {
    const res = await api.patch(`/jobs/${id}/apply-pack/review/${itemId}`, { action, text });
    return res.data as PackReviewData;
  },

  downloadApplyPackCv: (id: string) => downloadFile(`/jobs/${id}/apply-pack/cv.pdf`, "cv.pdf"),

  downloadApplyPackCoverLetter: (id: string) =>
    downloadFile(`/jobs/${id}/apply-pack/cover-letter.pdf`, "cover-letter.pdf"),

  hide: async (id: string, reason?: "too_senior" | "location" | "salary" | "other") => {
    const res = await api.delete(`/jobs/${id}`, { params: reason ? { reason } : undefined });
    return res.data;
  },
  unhide: async (id: string) => {
    await api.post(`/jobs/${id}/unhide`);
  },

  previewCleanup: async (req: {
    filter_type: "old" | "by_status" | "unrated";
    older_than_days?: number;
    statuses?: string[];
  }) => {
    const res = await api.post("/jobs/cleanup/preview", req);
    return res.data as { count: number; filter_type: string };
  },

  executeCleanup: async (req: {
    filter_type: "old" | "by_status" | "unrated";
    older_than_days?: number;
    statuses?: string[];
  }) => {
    const res = await api.delete("/jobs/cleanup", { data: req });
    return res.data as { deleted: number; filter_type: string };
  },
};

export const crawlerApi = {
  search: async () => {
    const res = await api.post("/crawler/search", undefined, { timeout: 300_000 }); // many boards
    return res.data;
  },
  status: async () => {
    const res = await api.get("/crawler/status");
    return res.data;
  },
};

/** The server answers {filename: null, structured: null} for a user with no CV. */
export const hasCv = (d: any): boolean => !!d && !!(d.filename || d.structured);

/** A settings save that has not answered in this long has failed. */
export const SAVE_TIMEOUT = 20_000;

export const cvApi = {
  upload: async (file: File) => {
    const form = new FormData();
    form.append("file", file);
    const res = await api.post("/cv/upload", form, {
      headers: { "Content-Type": "multipart/form-data" },
    });
    return res.data;
  },
  // No CV yet is an empty 200 from the server; callers get null, as they did for the old 404.
  get: async () => {
    const res = await api.get("/cv/me");
    return hasCv(res.data) ? (res.data as CVData) : null;
  },

  reviewed: async () => {
    await api.post("/cv/reviewed");
  },

  delete: async () => {
    await api.delete("/cv/me");
  },
};

export const userApi = {
  getFaq: async (q = "") => {
    const res = await api.get("/users/faq", { params: q ? { q } : {} });
    return res.data as {
      items: { id: string; question: string; answer: string }[];
      query?: string;
      answer?: {
        reply: string;
        faq_ids: string[];
        refuse: boolean;
        source?: string;
      } | null;
      hits?: { id: string; question: string; answer: string }[];
    };
  },
  getPreferences: async () => {
    const res = await api.get("/users/preferences");
    return res.data as UserPreferences;
  },
  updatePreferences: async (prefs: Partial<UserPreferences>) => {
    // Saves wait for each other, so a stuck one must end soon.
    const res = await api.patch("/users/preferences", prefs, { timeout: SAVE_TIMEOUT });
    return res.data;
  },
  defaultTimezone: async (timezone: string) => {
    await api.post("/users/timezone-default", { timezone });
  },
  tidyNotes: async (text: string) => {
    const res = await api.post("/users/notes/tidy", { text });
    return res.data.text as string;
  },
  checkBoard: async (entry: string) => {
    const res = await api.post("/users/ats-boards/check", { entry });
    return res.data as { ok: boolean; openings: number; message: string };
  },
  getCvTemplates: async () => {
    const res = await api.get("/users/cv-templates");
    return res.data as {
      templates: { id: string; label: string; font: string; blurb: string }[];
      selected: string;
      has_custom: boolean;
      custom_name: string;
      has_cv: boolean;
    };
  },
  getCvPreview: async (preset: string) => {
    const limit = deadline(WORK_TIMEOUT);
    const res = await fetch(buildUrl(`/users/cv-preview?preset=${encodeURIComponent(preset)}`), {
      headers: authHeaders(),
      signal: limit.signal,
    }).catch((e) => {
      throw limit.error(e);
    });
    limit.stop();
    if (!res.ok) {
      const body = await res.json().catch(() => null);
      throw new Error(detailText(body?.detail) || "Could not draw the preview. Try again.");
    }
    return {
      url: URL.createObjectURL(await res.blob()),
      sample: res.headers.get("X-Preview-Sample") === "true",
    };
  },
  getCvLatexTemplate: async () => {
    const res = await api.get("/users/cv-latex-template");
    return res.data as {
      has_custom: boolean;
      error?: string | null;
      name: string;
      updated_at?: string | null;
      preview: string;
    };
  },
  downloadCvLatexSample: async () => {
    const res = await api.get("/users/cv-latex-template/sample", {
      responseType: "blob",
    });
    const url = URL.createObjectURL(res.data);
    const a = document.createElement("a");
    a.href = url;
    a.download = "jobradar-sample-cv.tex";
    a.click();
    URL.revokeObjectURL(url);
  },
  uploadCvLatexTemplate: async (file: File) => {
    const form = new FormData();
    form.append("file", file);
    const res = await api.put("/users/cv-latex-template", form);
    return res.data as { ok: boolean; name: string };
  },
  deleteCvLatexTemplate: async () => {
    const res = await api.delete("/users/cv-latex-template");
    return res.data;
  },
  addMasterCvProject: async (payload: {
    name: string;
    description?: string;
    technologies?: string[];
  }) => {
    const res = await api.post("/users/cv/projects", payload);
    return res.data as { ok: boolean; projects_count: number };
  },
  addMasterCvExperience: async (payload: {
    title: string;
    company?: string;
    start?: string;
    end?: string;
    bullets?: string[];
  }) => {
    const res = await api.post("/users/cv/experience", payload);
    return res.data as { ok: boolean; experience_count: number };
  },
  addMasterCvSkills: async (payload: { category?: string; items: string[] }) => {
    const res = await api.post("/users/cv/skills", payload);
    return res.data as { ok: boolean; skills_count: number };
  },
  getSkillOverrides: async () => {
    const res = await api.get("/users/skill-overrides");
    return res.data as { overrides: { skill: string; context: string }[] };
  },
  addSkillOverride: async (skill: string, context: string) => {
    const res = await api.post(
      "/users/skill-overrides",
      { skill, context },
      { timeout: SAVE_TIMEOUT },
    );
    return res.data;
  },
  deleteSkillOverride: async (skill: string) => {
    const res = await api.delete(`/users/skill-overrides/${encodeURIComponent(skill)}`);
    return res.data;
  },

  getNotifications: async () => {
    const res = await api.get("/users/notifications");
    return res.data as {
      notifications: { kind: string; message: string; link: string; key: string }[];
      unseen_count: number;
    };
  },
  markNotificationsSeen: async () => {
    const res = await api.post("/users/notifications/seen");
    return res.data;
  },
  dismissNotification: async (key: string | string[]) => {
    const res = await api.post(
      "/users/notifications/dismiss",
      Array.isArray(key) ? { keys: key } : { key },
    );
    return res.data;
  },

  usePromoCode: async (code: string) => {
    const res = await api.post("/users/promo-code", { code });
    return res.data as { message: string; ends_at: string };
  },
  requestModel: async (requested_model: string, note: string, purpose: ModelPurpose = "rating") => {
    const res = await api.post("/users/rating-model-request", { requested_model, note, purpose });
    return res.data as { message: string; requested_model: string };
  },

  getAiModels: async (purpose: ModelPurpose) => {
    const res = await api.get("/users/ai-models", { params: { purpose } });
    return res.data as {
      models: AiModelCatalogEntry[];
      chosen?: { provider: string; model: string; est_credits: number | null } | null;
      /** The user's own pick is gone. now = the model used instead, "" = nothing until they pick. */
      replaced?: { now: string } | null;
    };
  },

  getCalibration: async () => {
    const res = await api.get("/users/calibration");
    return res.data as Calibration;
  },

  deleteCalibrationFeedback: async (jobId: string) => {
    await api.delete(`/users/calibration/feedback/${encodeURIComponent(jobId)}`);
  },

  deleteCalibrationRules: async (which: { rule: string } | { all: true }) => {
    await api.post("/users/calibration/rules/delete", which);
  },

  regenerateCalibrationNotes: async () => {
    const res = await api.post("/users/calibration-notes/regenerate");
    return res.data as { calibration_notes: string };
  },

  getDataSummary: async () => {
    const res = await api.get("/users/data-summary");
    return res.data;
  },

  exportData: async () => {
    const res = await api.get("/users/data-export");
    return res.data;
  },

  resetData: async (password: string, confirm: string) => {
    const res = await api.post("/users/data-reset", { password, confirm });
    return res.data as { jobs_deleted: number };
  },

  deleteAccount: async (password: string) => {
    await api.delete("/users/account", { data: { password } });
  },
};

// Admin APIs, these must be called with the full prefixed path when adminBasePath is present
// e.g. api.get(`${adminBasePath}/users`)
export const announcementsApi = {
  active: async () => {
    const res = await api.get("/announcements/active");
    return res.data.announcements as {
      id: string;
      title: string;
      body: string;
      kind: string;
      link_url?: string | null;
      link_label?: string | null;
    }[];
  },
  dismiss: async (id: string) => {
    await api.post(`/announcements/${id}/dismiss`);
  },
};

export const supportApi = {
  getMarketing: async () => (await api.get("/support/marketing")).data.opt_in as boolean,
  setMarketing: async (opt_in: boolean) => {
    await api.put("/support/marketing", { opt_in });
  },
  send: async (kind: string, message: string) => {
    const res = await api.post("/support/messages", { kind, message });
    return res.data as { message: string };
  },
};

export type CreditSettings = {
  margin_pct: number;
  credit_value_usd: number;
  free_daily_credits: number;
  free_monthly_credits: number;
};

export const adminApi = {
  inbox: async (basePath: string, show: "open" | "all") => {
    const res = await api.get(`${basePath}/inbox`, { params: { show } });
    return res.data as { open_count: number; messages: any[] };
  },
  setInboxStatus: async (basePath: string, id: string, status: "open" | "done") => {
    await api.patch(`${basePath}/inbox/${id}`, { status });
  },
  announcements: async (basePath: string) => {
    const res = await api.get(`${basePath}/announcements`);
    return res.data.announcements as any[];
  },
  announcementCreate: async (basePath: string, body: Record<string, unknown>) => {
    await api.post(`${basePath}/announcements`, body);
  },
  announcementToggle: async (basePath: string, id: string, active: boolean) => {
    await api.patch(`${basePath}/announcements/${id}`, { active });
  },
  announcementDelete: async (basePath: string, id: string) => {
    await api.delete(`${basePath}/announcements/${id}`);
  },
  inboxReply: async (basePath: string, id: string, body: string) => {
    await api.post(`${basePath}/inbox/${id}/reply`, { body });
  },
  mailSend: async (basePath: string, payload: Record<string, unknown>) => {
    const res = await api.post(`${basePath}/mail/send`, payload);
    return res.data as { message?: string; recipients: number; sample?: string[] };
  },
  mailLog: async (basePath: string) => {
    const res = await api.get(`${basePath}/mail/log`);
    return res.data as { mail: any[] };
  },
  aiEvents: async (basePath: string, params: Record<string, string | number>) => {
    const res = await api.get(`${basePath}/ai-events`, { params });
    return res.data as { summary: any; events: any[] };
  },
  chatRouting: async (basePath: string) => {
    const res = await api.get(`${basePath}/chat-routing`);
    return res.data as { enabled: boolean; strong: Record<string, string> };
  },
  saveChatRouting: async (
    basePath: string,
    body: { enabled: boolean; strong: Record<string, string> },
  ) => {
    const res = await api.put(`${basePath}/chat-routing`, body);
    return res.data as { enabled: boolean; strong: Record<string, string> };
  },
  downloadExport: async (basePath: string, name: string, format: "csv" | "json") => {
    const res = await api.get(`${basePath}/export/${name}`, {
      params: { format },
      responseType: "blob",
    });
    const url = URL.createObjectURL(res.data as Blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `jobradar-${name}-${new Date().toISOString().slice(0, 10)}.${format}`;
    a.click();
    URL.revokeObjectURL(url);
  },
  plans: async (basePath: string) => (await api.get(`${basePath}/plans`)).data,
  savePlan: async (basePath: string, id: string | null, body: Record<string, unknown>) => {
    if (id) await api.put(`${basePath}/plans/${id}`, body);
    else await api.post(`${basePath}/plans`, body);
  },
  deletePlan: async (basePath: string, id: string) => {
    await api.delete(`${basePath}/plans/${id}`);
  },
  setUserPlan: async (
    basePath: string,
    userId: string,
    body: {
      plan_id: string | null;
      days?: number | null;
      paid_usd?: number | null;
      key: string;
    },
  ) => {
    await api.put(`${basePath}/users/${userId}/plan`, body);
  },
  promos: async (basePath: string) => (await api.get(`${basePath}/promos`)).data,
  createPromo: async (basePath: string, body: Record<string, unknown>) => {
    await api.post(`${basePath}/promos`, body);
  },
  stopPromo: async (basePath: string, id: string) => {
    await api.post(`${basePath}/promos/${id}/stop`);
  },
  overview: async (basePath: string) => {
    const res = await api.get(`${basePath}/overview`);
    return res.data as any;
  },
  billing: async (basePath: string) => {
    const res = await api.get(`${basePath}/billing`);
    return res.data as { providers: any[]; prices: any[] };
  },
  billingTopup: async (basePath: string, provider: string, body: Record<string, unknown>) => {
    await api.post(`${basePath}/billing/${provider}/topup`, body);
  },
  billingThreshold: async (basePath: string, provider: string, low_usd: number) => {
    await api.put(`${basePath}/billing/${provider}/threshold`, { low_usd });
  },
  earnings: async (basePath: string) => {
    const res = await api.get(`${basePath}/earnings`);
    return res.data;
  },
  billingRenewal: async (
    basePath: string,
    source: string,
    renews_on: string,
    monthly_usd: string,
  ) => {
    await api.put(`${basePath}/billing/subscriptions/${source}`, {
      renews_on: renews_on || null,
      monthly_usd: monthly_usd === "" ? null : Number(monthly_usd),
    });
  },
  billingPrice: async (basePath: string, body: Record<string, unknown>) => {
    await api.put(`${basePath}/billing/prices`, body);
  },
  modelHealth: async (basePath: string, refresh = false) => {
    const res = await api.get(`${basePath}/model-health`, {
      params: refresh ? { refresh: true } : undefined,
    });
    return res.data as {
      checked_at: string | null;
      results: {
        purpose: string;
        label: string;
        provider: string;
        model: string;
        ok: boolean;
        error: string;
        source?: string;
      }[];
    };
  },
  searchUsage: async (basePath: string) => {
    const res = await api.get(`${basePath}/search-usage`);
    return res.data as SearchUsage;
  },
  searchRequests: async (basePath: string, params: Record<string, string | number>) => {
    const res = await api.get(`${basePath}/search-requests`, { params });
    return res.data as { total: number; requests: SearchRequestRow[] };
  },
  saveSearchSettings: async (basePath: string, body: Record<string, unknown>) => {
    const res = await api.patch(`${basePath}/search-settings`, body);
    return res.data;
  },
  healthReport: async (basePath: string) => {
    const res = await api.get(`${basePath}/health-report`);
    return res.data as any;
  },
  systemLog: async (basePath: string, days?: number) => {
    const res = await api.get(`${basePath}/system-log`, { params: { days } });
    return res.data as { source_alerts: any[]; failed_crawls: any[]; audit: any[]; mail: any[] };
  },
  listUsers: async (basePath: string, page = 1, limit = 50) => {
    const res = await api.get(`${basePath}/users`, { params: { page, limit } });
    return res.data as { users: any[]; total: number; page: number };
  },
  getUser: async (basePath: string, userId: string) => {
    const res = await api.get(`${basePath}/users/${userId}`);
    return res.data;
  },
  getAiSummary: async (basePath: string) => {
    const res = await api.get(`${basePath}/ai-summary`);
    return res.data;
  },
  updateAccess: async (
    basePath: string,
    userId: string,
    data: {
      search_limit?: number;
      rating_limit?: number;
      daily_token_limit?: number;
      monthly_token_limit?: number;
      notes?: string;
      full_access?: boolean;
      full_access_duration_hours?: number;
      reset_limits?: boolean;
    },
  ) => {
    const res = await api.patch(`${basePath}/users/${userId}/access`, data);
    return res.data;
  },
  grantCredits: async (
    basePath: string,
    messageId: string,
    data: { credits: number; months: number | null; paid_usd: number | null; key: string },
  ) => {
    const res = await api.post(`${basePath}/inbox/${messageId}/grant`, data);
    return res.data as { email_sent: boolean };
  },
  addCredits: async (
    basePath: string,
    userId: string,
    data: {
      credits: number;
      months?: number | null;
      paid_usd?: number | null;
      note?: string;
      key: string;
    },
  ) => {
    const res = await api.post(`${basePath}/users/${userId}/credits`, data);
    return res.data;
  },
  suspendUser: async (
    basePath: string,
    userId: string,
    data: { suspended: boolean; reason?: string },
  ) => {
    const res = await api.patch(`${basePath}/users/${userId}/suspend`, data);
    return res.data as {
      user_id: string;
      email: string;
      suspended: boolean;
      suspended_reason?: string;
    };
  },
  deleteUser: async (basePath: string, userId: string) => {
    const res = await api.delete(`${basePath}/users/${userId}`);
    return res.data as { deleted_user: string; deleted_jobs: number };
  },
  dismissModelRequest: async (basePath: string, userId: string, purpose: ModelPurpose) => {
    await api.delete(`${basePath}/users/${userId}/model-request`, { params: { purpose } });
  },
  setModel: async (
    basePath: string,
    userId: string,
    data: { provider: string; model: string; purpose: ModelPurpose },
  ) => {
    const res = await api.patch(`${basePath}/users/${userId}/model`, data);
    return res.data as {
      user_id: string;
      email: string;
      provider: string;
      model: string;
      purpose: ModelPurpose;
    };
  },
  listAiModels: async (basePath: string, purpose: ModelPurpose) => {
    const res = await api.get(`${basePath}/ai-models`, { params: { purpose } });
    return res.data as { models: AiModelCatalogEntry[] };
  },
  addAiModel: async (
    basePath: string,
    data: {
      provider: string;
      model: string;
      label?: string;
      purpose: ModelPurpose;
    },
  ) => {
    const res = await api.post(`${basePath}/ai-models`, data);
    return res.data as AiModelCatalogEntry;
  },
  testAiModel: async (basePath: string, data: { provider: string; model: string }) => {
    const res = await api.post(`${basePath}/ai-models/test`, data);
    return res.data as {
      ok: boolean;
      status?: string;
      error: string;
      sent?: { provider: string; model: string; prompt: string };
      received?: {
        text?: string;
        error?: string;
        ms?: number;
        tokens_in?: number | null;
        tokens_out?: number | null;
      };
    };
  },
  creditSettings: async (basePath: string) => {
    const res = await api.get(`${basePath}/billing/credit-settings`);
    return res.data as CreditSettings;
  },
  setCreditSettings: async (
    basePath: string,
    data: Pick<CreditSettings, "margin_pct" | "credit_value_usd"> & Partial<CreditSettings>,
  ) => {
    const res = await api.put(`${basePath}/billing/credit-settings`, data);
    return res.data as CreditSettings;
  },
  creditReport: async (basePath: string, days: 7 | 30) => {
    const res = await api.get(`${basePath}/billing/credit-report`, { params: { days } });
    return res.data as {
      days: number;
      models: {
        provider: string;
        model: string;
        calls: number;
        cost_usd: number;
        credits_charged: number;
        credits_value_usd: number;
        credits_absorbed: number;
        net_usd: number;
        unpriced_calls: number;
        below_cost: boolean;
      }[];
      total_cost_usd: number;
      total_value_usd: number;
      below_cost_models: string[];
    };
  },
  priceHistory: async (basePath: string, provider: string, model: string) => {
    const res = await api.get(`${basePath}/billing/price-history`, { params: { provider, model } });
    return res.data as { history: Record<string, any>[] };
  },
  priceLookup: async (basePath: string, provider: string, model: string) => {
    const res = await api.get(`${basePath}/billing/price-lookup`, { params: { provider, model } });
    return res.data as {
      price: {
        input_per_m: number;
        output_per_m: number;
        cached_input_per_m: number | null;
      } | null;
      source?: "saved" | "suggestion";
    };
  },
  refreshPriceSuggestions: async (basePath: string) => {
    const res = await api.post(`${basePath}/billing/price-suggestions/refresh`);
    return res.data as { ok: boolean; error?: string; listed?: number; not_listed?: number };
  },
  priceSuggestions: async (basePath: string) => {
    const res = await api.get(`${basePath}/billing/price-suggestions`);
    return res.data as {
      label: string;
      source: string;
      fetched_at: string | null;
      error: string | null;
      rows: {
        provider: string;
        model: string;
        stored: {
          input_per_m: number;
          output_per_m: number;
          cached_input_per_m: number | null;
        } | null;
        suggested: {
          input_per_m: number;
          output_per_m: number;
          cached_input_per_m: number | null;
        } | null;
        input_diff_pct: number | null;
        output_diff_pct: number | null;
      }[];
    };
  },
  applyPriceSuggestion: async (basePath: string, provider: string, model: string) => {
    const res = await api.post(`${basePath}/billing/price-suggestions/apply`, { provider, model });
    return res.data as { message: string };
  },
  listAiProviders: async (basePath: string) => {
    const res = await api.get(`${basePath}/ai-providers`);
    return res.data as {
      providers: {
        provider: string;
        has_key: boolean;
        enabled: boolean;
        note: string;
        note_default: string;
        min_interval_ms: number;
      }[];
    };
  },
  setAiProviderThrottle: async (basePath: string, provider: string, min_interval_ms: number) => {
    const res = await api.put(`${basePath}/ai-providers/${provider}/throttle`, { min_interval_ms });
    return res.data as { provider: string; min_interval_ms: number };
  },
  setAiProviderNote: async (basePath: string, provider: string, note: string) => {
    const res = await api.put(`${basePath}/ai-providers/${provider}/note`, { note });
    return res.data as { provider: string; note: string };
  },
  setAiProvider: async (basePath: string, provider: string, enabled: boolean) => {
    const res = await api.patch(`${basePath}/ai-providers/${provider}`, { enabled });
    return res.data as { provider: string; enabled: boolean };
  },
  updateAiModelEntry: async (
    basePath: string,
    catalogId: string,
    data: {
      provider?: string;
      model?: string;
      label?: string;
      active?: boolean;
      is_default?: boolean;
      is_backup?: boolean;
    },
  ) => {
    const res = await api.patch(`${basePath}/ai-models/${catalogId}`, data);
    return res.data as AiModelCatalogEntry;
  },
  deleteAiModelEntry: async (basePath: string, catalogId: string) => {
    const res = await api.delete(`${basePath}/ai-models/${catalogId}`);
    return res.data as { deleted: boolean };
  },
  cleanupJobs: async (
    basePath: string,
    payload: {
      user_id: string;
      filter_type:
        "all" | "old" | "unrated" | "low_score" | "below_score" | "by_status" | "auto_rejected";
      older_than_days?: number;
      max_score?: number;
      min_score?: number;
      statuses?: string[];
      dry_run: boolean;
    },
  ) => {
    const res = await api.post(`${basePath}/jobs/cleanup`, payload);
    return res.data as {
      dry_run: boolean;
      would_delete?: number;
      deleted?: number;
      filter_type: string;
      target_email?: string;
    };
  },
};

/** @deprecated use jobsApi.fetchUrl, kept as alias for ManualJDModal */
export const scrapeApi = {
  fetchJobFromUrl: (url: string) => jobsApi.fetchUrl(url),
};
