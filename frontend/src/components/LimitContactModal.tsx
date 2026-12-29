import { useState } from "react";
import { AlertCircle, Send } from "lucide-react";
import { toast } from "react-hot-toast";
import { supportApi } from "../api";
import { Overlay } from "./Modal";
import { APP_NAME } from "../config";

export type LimitKind =
  "rating" | "search" | "token_daily" | "token_monthly" | "apply_pack" | "cv_upload" | "chat";

type Copy = { title: string; subtitle: string; body: React.ReactNode; subject: string };

const TOMORROW = "It resets at midnight your time. Email us if you need more today.";

const COPY: Record<LimitKind, Copy> = {
  rating: {
    title: "You have scored today's jobs",
    subtitle: "Free accounts can score a set number of jobs each day.",
    body: TOMORROW,
    subject: `${APP_NAME}: more job scores`,
  },
  search: {
    title: "You have searched enough for today",
    subtitle: "Free accounts can run a few job searches each day.",
    body: TOMORROW,
    subject: `${APP_NAME}: more searches`,
  },
  token_daily: {
    title: "You have used your AI credits for today",
    subtitle: "Scoring jobs, reading CVs, chat and tailored CVs all use them.",
    body: "They reset at midnight your time. Need more now? Email us to buy credits and we will set it up.",
    subject: `${APP_NAME}: buy more AI credits`,
  },
  token_monthly: {
    title: "You have used this month's AI credits",
    subtitle: "Scoring jobs, reading CVs and chat all use it.",
    body: "They reset on the 1st of next month. Email us to buy more credits before then.",
    subject: `${APP_NAME}: buy more AI credits`,
  },
  apply_pack: {
    title: "You have made today's CV and cover letter",
    subtitle: "Free accounts can make one tailored CV and cover letter a day.",
    body: TOMORROW,
    subject: `${APP_NAME}: more tailored CVs`,
  },
  cv_upload: {
    title: "CV uploads used for today",
    subtitle: "Each upload is read by AI, so free accounts get a few a day.",
    body: <>Uploads that failed to read did not count. {TOMORROW}</>,
    subject: `${APP_NAME}: more CV uploads`,
  },
  chat: {
    title: "Job chat limit reached",
    subtitle: "Free accounts get a set number of AI replies a day.",
    body: TOMORROW,
    subject: `${APP_NAME}: more chat replies`,
  },
};

export function parseLimitKindFromDetail(detail: string): LimitKind {
  const lower = detail.toLowerCase();
  if (lower.includes("token") || lower.includes("credit")) {
    return /\/month|monthly|this month/.test(lower) ? "token_monthly" : "token_daily";
  }
  if (lower.includes("apply pack") || lower.includes("premium feature")) {
    return "apply_pack";
  }
  if (lower.includes("cv upload")) return "cv_upload";
  if (lower.includes("chat limit")) return "chat";
  if (lower.includes("search")) return "search";
  return "rating";
}

// These 429s only need a short wait, so no window for them.
const JUST_WAIT = /too many requests|in use by another request/i;

/** Which "you are out" window a failed request should open, if any. Decided by the
 * 429 status, so new server wording still opens it. */
export function limitKindFor(status: number | undefined, detail: string): LimitKind | null {
  if (status !== 429 || JUST_WAIT.test(detail)) return null;
  return parseLimitKindFromDetail(detail);
}

export function LimitContactModal({ kind, onClose }: { kind: LimitKind; onClose: () => void }) {
  const copy = COPY[kind];
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const send = async () => {
    setSending(true);
    try {
      await supportApi.send(
        "more_credits",
        `${copy.subject}

${text.trim() || "I would like more access."}`,
      );
      toast.success("Sent. We will reply by email.");
      onClose();
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || "Could not send. Try again.");
    } finally {
      setSending(false);
    }
  };

  return (
    <Overlay
      role="dialog"
      aria-modal="true"
      aria-labelledby="limit-modal-title"
      onEscape={onClose}
      onClick={onClose}
      dim={0.72}
      blur
    >
      <div
        onClick={(e) => e.stopPropagation()}
        style={{
          background: "var(--bg-card)",
          color: "var(--text)",
          borderRadius: "var(--radius-lg)",
          padding: "var(--space-6)",
          maxWidth: 420,
          width: "100%",
          boxShadow: "var(--shadow-lg)",
          border: "1px solid var(--border)",
        }}
      >
        <div
          style={{
            display: "flex",
            alignItems: "center",
            gap: "var(--space-3)",
            marginBottom: "var(--space-4)",
          }}
        >
          <div
            style={{
              width: 42,
              height: 42,
              background: "var(--danger-bg)",
              border: "1px solid var(--danger-border)",
              borderRadius: "50%",
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              flexShrink: 0,
            }}
          >
            <AlertCircle size={22} color="var(--danger)" />
          </div>
          <div>
            <h3
              id="limit-modal-title"
              style={{
                margin: 0,
                fontSize: "var(--text-xl)",
                fontWeight: 600,
                color: "var(--text)",
              }}
            >
              {copy.title}
            </h3>
            <p
              style={{
                margin: "var(--space-1) 0 0",
                fontSize: "var(--text-sm)",
                color: "var(--text-secondary)",
                lineHeight: 1.45,
              }}
            >
              {copy.subtitle}
            </p>
          </div>
        </div>

        <div
          style={{
            background: "var(--danger-bg)",
            border: "1px solid var(--danger-border)",
            color: "var(--text-secondary)",
            padding: "var(--space-3) var(--space-4)",
            borderRadius: "var(--radius)",
            marginBottom: "var(--space-5)",
            fontSize: "var(--text-base)",
            lineHeight: 1.6,
          }}
        >
          <div style={{ color: "var(--text)" }}>{copy.body}</div>
        </div>

        <div style={{ display: "flex", gap: "var(--space-3)", flexWrap: "wrap" }}>
          <textarea
            value={text}
            onChange={(e) => setText(e.target.value)}
            maxLength={1500}
            rows={3}
            placeholder="Tell us what you need (optional)"
            aria-label="Message to the team"
            className="input"
            style={{ flex: "1 1 100%", resize: "vertical" }}
          />
          <button
            type="button"
            onClick={send}
            disabled={sending}
            className="btn btn-primary"
            style={{ flex: "1 1 180px", gap: "var(--space-2)" }}
          >
            <Send size={16} /> {sending ? "Sending..." : "Ask for more access"}
          </button>
          <button
            type="button"
            onClick={onClose}
            className="btn btn-ghost"
            style={{ flex: "0 1 auto" }}
          >
            Maybe later
          </button>
        </div>

        <div
          style={{
            fontSize: "var(--text-xs)",
            color: "var(--text-muted)",
            textAlign: "center",
            marginTop: "var(--space-4)",
            lineHeight: 1.55,
          }}
        >
          Daily limits reset at{" "}
          <strong style={{ color: "var(--text-secondary)" }}>
            midnight in your local timezone
          </strong>
          <br />
          We reply to the email on your account.
        </div>
      </div>
    </Overlay>
  );
}
