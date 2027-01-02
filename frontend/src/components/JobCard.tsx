import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ExternalLink, Building2, MapPin, EyeOff, MessageSquare, Clock } from "lucide-react";
import toast from "react-hot-toast";
import { ScoreBadge } from "./ScoreBadge";
import { RejectReasonModal } from "./RejectReasonModal";
import { HideReasonModal, type HideReason } from "./HideReasonModal";
import { jobsApi } from "../api/index";
import type { Job, JobStatus, Props } from "../types";
import { timeAgo } from "../utils/time";
import { ageLabel } from "../utils/jobAge";
import { closingBadge } from "../utils/closing";
import { StillOpenButton } from "./StillOpenButton";
import { safeHttpUrl, sourceLabel } from "../utils/jobLabels";
import { APP_NAME } from "../config";

function fullDate(dateStr?: string): string {
  if (!dateStr) return "";
  const d = new Date(dateStr);
  return isNaN(d.getTime()) ? "" : d.toLocaleString();
}

type Freshness = "today" | "recent" | null;

function getFreshness(crawledAt?: string): Freshness {
  if (!crawledAt) return null;
  const d = new Date(crawledAt);
  if (isNaN(d.getTime())) return null;
  const diffHours = (Date.now() - d.getTime()) / 36e5;
  if (diffHours < 24) return "today";
  if (diffHours < 72) return "recent";
  return null;
}

const STATUSES: JobStatus[] = [
  "NEW",
  "SAVED",
  "APPLIED",
  "INTERVIEWING",
  "OFFER",
  "REJECTED",
  "FOLLOWUP",
  "HALF_APPLIED",
];

const STATUS_COLORS: Record<JobStatus, string> = {
  NEW: "var(--text-muted)",
  SAVED: "var(--status-saved)",
  APPLIED: "var(--accent)",
  INTERVIEWING: "var(--warning)",
  OFFER: "var(--success)",
  REJECTED: "var(--danger)",
  FOLLOWUP: "var(--status-followup)",
  HALF_APPLIED: "var(--purple)",
};

const REJECTION_QUOTES = [
  "Every no gets you closer to a yes. Keep going.",
  "Rejection is redirection. Something better is coming.",
  "Even the best get rejected. It's part of the process.",
  "One door closes, a better one opens.",
  "Thomas Edison failed 10,000 times before the lightbulb. You got this.",
  "A 'no' today doesn't cancel the 'yes' coming next week.",
  "Michael Jordan got cut from his high school team. Look him up.",
  "This role wasn't it. The right one hasn't opened yet, that's all this means.",
  "You didn't lose a job, you avoided one that wasn't a fit. Onward.",
  "Every strong candidate racks up rejections on the way to an offer. You're on track.",
  "Companies pass on great people constantly, for budget, timing, internal politics. Rarely about you.",
  "Stephen King's first novel got 30 rejections. He kept a spike on the wall for them.",
  "Interview reps are still reps. This one counts toward the next win.",
  "The market is noisy right now. Your skills didn't just get worse because of one 'no'.",
  "Log it, forget it, apply to the next one. Momentum beats dwelling.",
  "J.K. Rowling was rejected by 12 publishers before Harry Potter took off.",
  "Some of the best hires were someone else's rejected candidate first.",
  "This just means the timing or fit was off, not that you're not good enough.",
  "Keep the applications moving. Volume plus quality is how offers happen.",
  "Take five minutes to feel it, then get back to the next role. You've got this.",
];

function extractCompany(job: Job): string {
  // @ts-ignore
  if (job.company) return job.company;
  const parts = job.title.split("\u2014");
  return parts.length > 1 ? parts[1].trim() : "";
}

function cleanTitle(job: Job): string {
  const company = extractCompany(job);
  if (company && job.title.includes("\u2014")) {
    return job.title.split("\u2014")[0].trim();
  }
  return job.title;
}

/** Canvas-style fit bar: one green segment per strength, one amber per gap. */
export function FitSegments({ job, size = "sm" }: { job: Job; size?: "sm" | "lg" }) {
  const met = Math.min(job.matched_strengths?.length ?? 0, 8);
  const gaps = Math.min(job.gaps?.length ?? 0, 8 - met);
  if (met + gaps === 0) return null;
  return (
    <span className={`fit-segs fit-segs--${size}`} aria-hidden="true">
      {Array.from({ length: met + gaps }, (_, i) => (
        <span key={i} className={i < met ? "is-met" : "is-gap"} />
      ))}
    </span>
  );
}

/** First sentence of the verdict, short enough for one list line. */
export function shortWhy(verdict?: string): string {
  const v = (verdict || "").trim();
  if (!v || v.startsWith("__")) return "";
  const first = v.split(/(?<=[.!?])\s/)[0];
  return first.length > 160 ? first.slice(0, 157).trimEnd() + "..." : first;
}

export function JobCard({
  job,
  onStatusChange,
  onHidden,
  variant,
  filtered,
}: Props & { variant?: "row"; filtered?: boolean }) {
  const navigate = useNavigate();
  const [showRejectPrompt, setShowRejectPrompt] = useState(false);
  const [showHidePrompt, setShowHidePrompt] = useState(false);
  const openChat = () => navigate(`/jobs/${job.id}`);

  const [currentStatus, setCurrentStatus] = useState<JobStatus>(job.status);
  const [saving, setSaving] = useState(false);
  useEffect(() => setCurrentStatus(job.status), [job.status]); // changed in another tab

  const company = extractCompany(job);
  const title = cleanTitle(job);
  // @ts-ignore
  const location = job.location as string | undefined;
  // Prefer the source's real posting date; fall back to when we pulled it.
  const closing = closingBadge(job.closes_at, job.listing_closed);
  const postedTime = timeAgo(job.posted_at_actual || job.crawled_at);
  const postedLabel = job.posted_at_actual ? "Posted" : "Pulled";
  // "Posted 12 days ago" or "Added 12 days ago": the age the Old tag and Old jobs go by.
  const ageText = ageLabel(job) || (postedTime ? `${postedLabel} ${postedTime}` : "");
  const isOld = job.age_bucket === "aging" || job.age_bucket === "old";
  const timeTooltip = [
    job.posted_at_actual && `Posted: ${fullDate(job.posted_at_actual)}`,
    job.crawled_at && `Pulled by ${APP_NAME}: ${fullDate(job.crawled_at)}`,
    job.rated_at && `Rated: ${fullDate(job.rated_at)}`,
  ]
    .filter(Boolean)
    .join("\n");
  const freshness = getFreshness(job.crawled_at);

  const handleStatus = async (status: JobStatus) => {
    setSaving(true);
    try {
      await jobsApi.updateStatus(job.id, status);
      setCurrentStatus(status);
      onStatusChange?.();
      if (status === "REJECTED") {
        const quote = REJECTION_QUOTES[Math.floor(Math.random() * REJECTION_QUOTES.length)];
        toast(quote, { duration: 4500 });
        setShowRejectPrompt(true);
      } else if (status === "OFFER") {
        toast.success("Congrats on the offer! 🎉", { duration: 4000 });
      } else {
        toast.success(`Moved to ${status.replace("_", " ")}`);
      }
    } catch {
      toast.error("Failed to update");
    } finally {
      setSaving(false);
    }
  };

  const handleHide = async (reason: HideReason | null) => {
    try {
      await jobsApi.hide(job.id, reason ?? undefined);
      toast.success(
        (t) => (
          <span>
            Job removed from your list{" "}
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              onClick={async () => {
                toast.dismiss(t.id);
                try {
                  await jobsApi.unhide(job.id);
                  onHidden?.(); // reloads the list, so the job comes back
                } catch {
                  toast.error("Could not bring the job back");
                }
              }}
            >
              Undo
            </button>
          </span>
        ),
        { duration: 8000 },
      );
      onHidden?.();
    } catch {
      toast.error("Could not remove job");
    }
  };

  const showAnyway = async () => {
    try {
      await jobsApi.unhide(job.id);
      toast.success("Back on your list");
      onHidden?.();
    } catch {
      toast.error("Could not bring the job back");
    }
  };

  const isHighScore = job.score !== null && job.score >= 8;
  const isGoodScore = job.score !== null && job.score >= 6 && job.score < 8;
  const isRating = !!job.rating_in_progress;
  const thin = !!job.insufficient_info && !isRating;
  const isUnrated = job.score === null && !isRating && !thin;

  const borderColor = isHighScore
    ? "var(--success)"
    : isGoodScore
      ? "var(--warning)"
      : "transparent";

  const prompts = (
    <>
      {showRejectPrompt && (
        <RejectReasonModal
          jobTitle={title}
          onSubmit={async (reason) => {
            setShowRejectPrompt(false);
            if (reason) {
              try {
                await jobsApi.updateStatus(job.id, "REJECTED", reason);
              } catch {
                // Optional note, not worth surfacing an error for.
              }
            }
          }}
        />
      )}

      {showHidePrompt && (
        <HideReasonModal
          jobTitle={title}
          onCancel={() => setShowHidePrompt(false)}
          onSubmit={(reason) => {
            setShowHidePrompt(false);
            handleHide(reason);
          }}
        />
      )}
    </>
  );

  // The card opens the job page, where the full description can be pasted.
  const preview = (
    <>
      Short preview only.{" "}
      {safeHttpUrl(job.url) && (
        <a
          href={safeHttpUrl(job.url)}
          target="_blank"
          rel="noopener noreferrer"
          onClick={(e) => e.stopPropagation()}
        >
          Original listing
        </a>
      )}{" "}
      Open the job to paste the full description.
    </>
  );

  if (variant === "row") {
    const where = [company, location, ageText.toLowerCase()].filter(Boolean).join(", ");
    const why = isUnrated ? "Not scored yet." : shortWhy(job.verdict);
    const saved = currentStatus === "SAVED";
    return (
      <>
        <li className="dn-row" onClick={openChat}>
          <div
            className="dn-row-score"
            role="img"
            aria-label={
              job.score != null
                ? `Fit ${job.score} out of 10`
                : isRating
                  ? "Scoring now"
                  : thin
                    ? "Not enough information to score"
                    : "Not scored yet"
            }
          >
            {job.score != null ? (
              <>
                <span className="dn-row-num">
                  {job.score}
                  <small> /10</small>
                </span>
                <FitSegments job={job} />
              </>
            ) : (
              <span className="dn-row-unscored">
                {isRating ? "Scoring..." : thin ? "No info" : "New"}
              </span>
            )}
          </div>
          <div className="dn-row-body">
            <a
              href={`/jobs/${job.id}`}
              className="dn-row-title"
              onClick={(e) => {
                e.preventDefault();
                e.stopPropagation();
                openChat();
              }}
            >
              {title}
            </a>
            {where && <p className="dn-row-where">{where}</p>}
            {why && <p className="dn-row-why">{why}</p>}
            {job.score_outdated && (
              <p className="dn-row-where">Scored with your old CV. Open it to score it again.</p>
            )}
            {job.work_rights_note && <p className="dn-row-where">{job.work_rights_note}</p>}
            {!!job.years_asked && <p className="dn-row-where">Asks for {job.years_asked}+ years</p>}
            {job.short_preview && <p className="dn-row-where">{preview}</p>}
          </div>
          <div className="dn-row-actions">
            <button
              type="button"
              className="dn-btn"
              aria-pressed={saved}
              disabled={saving}
              aria-label={`${saved ? "Unsave" : "Save"} ${title}`}
              onClick={(e) => {
                e.stopPropagation();
                handleStatus(saved ? "NEW" : "SAVED");
              }}
            >
              {saved ? "Saved" : "Save"}
            </button>
            {filtered ? (
              <button
                type="button"
                className="dn-link"
                aria-label={`Show anyway ${title}`}
                onClick={(e) => {
                  e.stopPropagation();
                  void showAnyway();
                }}
              >
                Show anyway
              </button>
            ) : (
              <button
                type="button"
                className="dn-link"
                onClick={(e) => {
                  e.stopPropagation();
                  setShowHidePrompt(true);
                }}
              >
                Not for me
              </button>
            )}
          </div>
        </li>
        {prompts}
      </>
    );
  }

  return (
    <>
      <div
        onClick={openChat}
        className={`card card-hover job-card${job.auto_reject ? " is-rejected" : ""}`}
        style={{
          borderLeft: `3px solid ${borderColor}`,
          cursor: "pointer",
        }}
      >
        {/* Header row */}
        <div className="job-card-header-row">
          <div style={{ flex: 1, minWidth: 0 }}>
            <div className="job-card-meta-row">
              <span
                style={{
                  fontSize: "var(--text-xs)",
                  fontWeight: 600,
                  letterSpacing: "0.05em",
                  textTransform: "uppercase",
                  color: "var(--text-muted)",
                }}
              >
                {sourceLabel(job.source)}
              </span>
              {job.short_preview && (
                <span style={{ fontSize: "var(--text-xs)", color: "var(--text-muted)" }}>
                  {preview}
                </span>
              )}
              {ageText && (
                <span
                  title={timeTooltip}
                  style={{
                    fontSize: "var(--text-xs)",
                    color: "var(--text-muted)",
                    display: "flex",
                    alignItems: "center",
                    gap: "var(--space-1)",
                  }}
                >
                  <Clock size={10} /> {ageText}
                </span>
              )}
              {isOld && (
                <span
                  className="job-old-tag"
                  title="Nobody has touched this job and it has been listed a while"
                  style={{
                    fontSize: "var(--text-xs)",
                    fontWeight: 600,
                    color: "var(--text-muted)",
                    border: "1px solid var(--border)",
                    borderRadius: "var(--radius-sm)",
                    padding: "0 var(--space-1)",
                  }}
                >
                  Old
                </span>
              )}
              {job.needs_followup && (
                <span
                  style={{
                    fontSize: "var(--text-xs)",
                    fontWeight: 600,
                    color: "var(--warning, var(--text-muted))",
                  }}
                >
                  No reply yet, follow up?
                </span>
              )}
              {freshness === "today" && (
                <span
                  style={{
                    fontSize: "var(--text-xs)",
                    fontWeight: 600,
                    color: "var(--success)",
                    letterSpacing: "0.03em",
                  }}
                >
                  NEW
                </span>
              )}
              {freshness === "recent" && (
                <span
                  style={{
                    display: "inline-flex",
                    alignItems: "center",
                    gap: "var(--space-1)",
                    fontSize: "var(--text-xs)",
                    fontWeight: 500,
                    color: "var(--text-muted)",
                  }}
                >
                  <span
                    style={{
                      width: 6,
                      height: 6,
                      borderRadius: "50%",
                      background: "var(--border-strong)",
                      display: "inline-block",
                    }}
                  />
                  Recent
                </span>
              )}
              {isHighScore && (
                <span
                  className="badge"
                  style={{
                    background: "var(--success-bg)",
                    color: "var(--success)",
                    border: "1px solid var(--success-border)",
                  }}
                >
                  Strong match
                </span>
              )}
              {job.apply_pack_ready && !job.apply_pack_in_progress && (
                <span
                  className="badge"
                  style={{
                    background: "var(--success-bg)",
                    color: "var(--success)",
                    border: "1px solid var(--success-border)",
                  }}
                >
                  CV ready
                </span>
              )}
              {job.apply_pack_in_progress && (
                <span
                  className="badge"
                  style={{
                    background: "var(--accent-light)",
                    color: "var(--accent)",
                    border: "1px solid var(--border)",
                  }}
                >
                  CV on the way
                </span>
              )}
              {closing && (
                <span
                  className="badge"
                  style={{
                    background:
                      closing.tone === "danger"
                        ? "var(--danger-bg)"
                        : closing.tone === "warning"
                          ? "var(--warning-bg)"
                          : "transparent",
                    color:
                      closing.tone === "danger"
                        ? "var(--danger)"
                        : closing.tone === "warning"
                          ? "var(--warning)"
                          : "var(--text-muted)",
                    border: `1px solid ${
                      closing.tone === "danger"
                        ? "var(--danger-border)"
                        : closing.tone === "warning"
                          ? "var(--warning-border)"
                          : "var(--border)"
                    }`,
                  }}
                >
                  {closing.label}
                </span>
              )}
              <StillOpenButton job={job} />
              {job.auto_reject && (
                <span
                  className="badge"
                  style={{
                    background: "var(--danger-bg)",
                    color: "var(--danger)",
                    border: "1px solid var(--danger-border)",
                  }}
                >
                  Auto-reject
                </span>
              )}
            </div>

            <h3 className="job-card-title">{title}</h3>

            {(company || location) && (
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: "var(--space-3)",
                  flexWrap: "wrap",
                }}
              >
                {company && (
                  <span
                    style={{
                      display: "flex",
                      alignItems: "center",
                      gap: "var(--space-1)",
                      fontSize: "var(--text-xs)",
                      color: "var(--text-secondary)",
                      minWidth: 0,
                    }}
                  >
                    <Building2 size={11} style={{ flexShrink: 0 }} />
                    <span
                      style={{
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                        whiteSpace: "nowrap",
                        maxWidth: 130,
                      }}
                    >
                      {company}
                    </span>
                  </span>
                )}
                {location && (
                  <span
                    style={{
                      display: "flex",
                      alignItems: "center",
                      gap: "var(--space-1)",
                      fontSize: "var(--text-xs)",
                      color: "var(--text-secondary)",
                      minWidth: 0,
                      flex: "1 1 auto",
                    }}
                  >
                    <MapPin size={11} style={{ flexShrink: 0 }} />
                    <span
                      style={{
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                        whiteSpace: "nowrap",
                      }}
                    >
                      {location}
                    </span>
                  </span>
                )}
              </div>
            )}
          </div>

          <div
            style={{
              display: "flex",
              flexDirection: "column",
              alignItems: "flex-end",
              gap: "var(--space-2)",
              flexShrink: 0,
            }}
          >
            <ScoreBadge score={job.score} size="md" loading={isRating} insufficient={thin} />
            {safeHttpUrl(job.url) && (
              <a
                href={safeHttpUrl(job.url)}
                target="_blank"
                rel="noopener noreferrer"
                onClick={(e) => e.stopPropagation()}
                style={{ color: "var(--text-muted)", display: "flex" }}
              >
                <ExternalLink size={12} />
              </a>
            )}
          </div>
        </div>

        {/* Verdict - clamped at 2 lines, ellipsis not mid-word cut */}
        <div style={{ flex: 1, minHeight: 0, marginBottom: "var(--space-3)" }}>
          {isRating ? (
            <p
              style={{
                fontSize: "var(--text-xs)",
                color: "var(--accent)",
                margin: 0,
                display: "flex",
                alignItems: "center",
                gap: "var(--space-2)",
              }}
            >
              <span className="score-badge-spinner" style={{ width: 10, height: 10 }} />
              AI is rating this job against your CV…
            </p>
          ) : !isUnrated && job.verdict && job.verdict !== "Not rated yet" ? (
            <p
              style={{
                fontSize: "var(--text-sm)",
                color: "var(--text-secondary)",
                margin: 0,
                lineHeight: 1.55,
                display: "-webkit-box",
                WebkitLineClamp: 2,
                WebkitBoxOrient: "vertical",
                overflow: "hidden",
                textOverflow: "ellipsis",
              }}
            >
              {job.verdict}
            </p>
          ) : (
            <p style={{ fontSize: "var(--text-xs)", color: "var(--text-muted)", margin: 0 }}>
              {isUnrated
                ? "Not scored yet. Use Score jobs at the top, or open it to score it."
                : ""}
            </p>
          )}
          {job.work_rights_note && (
            <p style={{ fontSize: "var(--text-xs)", color: "var(--warning)", margin: 0 }}>
              {job.work_rights_note}
            </p>
          )}
          {job.score_outdated && (
            <p style={{ fontSize: "var(--text-xs)", color: "var(--text-muted)", margin: 0 }}>
              Scored with your old CV. Open it to score it again.
            </p>
          )}
          {!isUnrated && !isRating && (job.matched_strengths.length > 0 || job.gaps.length > 0) && (
            <div
              style={{
                display: "flex",
                gap: "var(--space-2)",
                marginTop: "var(--space-2)",
                flexWrap: "wrap",
              }}
            >
              {job.matched_strengths.length > 0 && (
                <span
                  className="badge"
                  style={{
                    background: "var(--success-bg)",
                    color: "var(--success)",
                    border: "1px solid var(--success-border)",
                  }}
                >
                  ✓ {job.matched_strengths.length} strength
                  {job.matched_strengths.length !== 1 ? "s" : ""}
                </span>
              )}
              {job.gaps.length > 0 && (
                <span
                  className="badge"
                  style={{
                    background: "var(--warning-bg)",
                    color: "var(--warning)",
                    border: "1px solid var(--warning-border)",
                  }}
                >
                  △ {job.gaps.length} gap{job.gaps.length !== 1 ? "s" : ""}
                </span>
              )}
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="job-card-footer">
          <select
            value={currentStatus}
            disabled={saving}
            onClick={(e) => e.stopPropagation()}
            onChange={(e) => handleStatus(e.target.value as JobStatus)}
            className="job-card-status-select"
            style={{ color: STATUS_COLORS[currentStatus] }}
          >
            {STATUSES.map((s) => (
              <option
                key={s}
                value={s}
                style={{ color: "var(--text)", background: "var(--bg-card)" }}
              >
                {s.replace("_", " ")}
              </option>
            ))}
          </select>

          <div className="job-card-footer-actions">
            <button
              onClick={(e) => {
                e.stopPropagation();
                setShowHidePrompt(true);
              }}
              className="btn btn-ghost job-card-icon-btn"
              title="Remove from list"
            >
              <EyeOff size={13} />
            </button>
            <button
              onClick={(e) => {
                e.stopPropagation();
                openChat();
              }}
              className="btn btn-ghost job-card-icon-btn"
              title="Open job chat"
            >
              <MessageSquare size={13} />
            </button>
          </div>
        </div>
      </div>

      {prompts}
    </>
  );
}
