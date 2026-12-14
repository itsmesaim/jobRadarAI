import { useEffect, useState } from "react";
import toast from "react-hot-toast";
import { jobsApi } from "../api/index";
import { getErrorDetail } from "../api/client";
import { Overlay } from "./Modal";
import type { PackReviewAction, PackReviewData, PackReviewItem } from "../types";

type Kind = "cv" | "cover";
type Act = (itemId: string, action: PackReviewAction, text?: string) => void;

const FROM = { cv: "Your CV", job: "Job posting", about: "About you" };
const STATE = { pending: "To review", accepted: "Accepted", edited: "Edited", removed: "Removed" };
const muted = { color: "var(--text-secondary)", fontSize: "var(--text-sm)" };
const row = { display: "flex", gap: "var(--space-2)", flexWrap: "wrap" as const };

function Row({ item, busy, onAct }: { item: PackReviewItem; busy: boolean; onAct: Act }) {
  const [draft, setDraft] = useState<string | null>(null);
  const button = (label: string, onClick: () => void, primary = false) => (
    <button
      type="button"
      className={`btn ${primary ? "btn-primary" : "btn-secondary"}`}
      disabled={busy}
      onClick={onClick}
    >
      {label}
    </button>
  );
  return (
    <li style={{ borderTop: "1px solid var(--border)", padding: "var(--space-4) 0" }}>
      <div style={{ display: "flex", gap: "var(--space-4)", flexWrap: "wrap" }}>
        <div style={{ flex: "1 1 260px" }}>
          <div style={muted}>{STATE[item.state]}</div>
          {draft === null ? (
            <p
              style={{
                margin: "var(--space-1) 0",
                textDecoration: item.state === "removed" ? "line-through" : "none",
              }}
            >
              {item.text}
            </p>
          ) : (
            <textarea
              value={draft}
              maxLength={600}
              rows={4}
              aria-label="Edit this line"
              style={{ width: "100%" }}
              onChange={(e) => setDraft(e.target.value)}
            />
          )}
        </div>
        <div style={{ flex: "1 1 260px", ...muted }}>
          {item.sources.length === 0 && <p style={{ margin: 0 }}>No source found. Check it.</p>}
          {item.sources.map((s, i) => (
            <p key={i} style={{ margin: "0 0 var(--space-1)" }}>
              <strong>{FROM[s.from]}:</strong> {s.text}
            </p>
          ))}
        </div>
      </div>
      <div style={row}>
        {draft === null ? (
          <>
            {button("Accept", () => onAct(item.id, "accept"), item.state === "pending")}
            {button("Edit", () => setDraft(item.text))}
            {item.state !== "removed" && button("Remove", () => onAct(item.id, "remove"))}
          </>
        ) : (
          <>
            {button(
              "Save",
              () => {
                if (!draft.trim()) return;
                onAct(item.id, "edit", draft);
                setDraft(null);
              },
              true,
            )}
            {button("Cancel", () => setDraft(null))}
          </>
        )}
      </div>
    </li>
  );
}

export function PackReviewView({
  data,
  busy,
  onAct,
  onDownload,
  onClose,
}: {
  data: PackReviewData;
  busy: boolean;
  onAct: Act;
  onDownload: (kind: Kind) => void;
  onClose: () => void;
}) {
  const anyway = data.pending > 0 ? " anyway" : "";
  const groups = [...new Set(data.items.map((i) => i.where))];
  return (
    <div
      className="card"
      style={{
        width: "100%",
        maxWidth: 880,
        maxHeight: "90vh",
        overflowY: "auto",
        padding: "var(--space-6)",
      }}
    >
      <h3 id="pack-review-title" style={{ marginTop: 0 }}>
        {data.pending > 0 ? "Review these lines before you download" : "Your reviewed lines"}
      </h3>
      <p style={muted}>
        Each line the AI wrote or changed is shown beside what it came from. Bullets worded as in
        your CV are not listed.
      </p>
      <div style={{ ...row, alignItems: "center", justifyContent: "space-between" }}>
        <span>
          {data.pending} left to review. Cover letter: {data.letter_words} words
          {data.has_opening ? "" : ", no opening"}.
        </span>
        {data.pending > 0 && (
          <button
            type="button"
            className="btn btn-secondary"
            disabled={busy}
            onClick={() => onAct("all", "accept")}
          >
            Accept all
          </button>
        )}
      </div>
      {groups.map((group) => (
        <section key={group}>
          <h4 style={{ marginBottom: 0 }}>{group}</h4>
          <ul style={{ listStyle: "none", padding: 0, margin: 0 }}>
            {data.items
              .filter((i) => i.where === group)
              .map((item) => (
                <Row key={item.id} item={item} busy={busy} onAct={onAct} />
              ))}
          </ul>
        </section>
      ))}
      <div style={{ ...row, marginTop: "var(--space-4)" }}>
        <button
          type="button"
          className="btn btn-primary"
          disabled={busy}
          onClick={() => onDownload("cv")}
        >
          {`Download CV${anyway}`}
        </button>
        <button
          type="button"
          className="btn btn-primary"
          disabled={busy}
          onClick={() => onDownload("cover")}
        >
          {`Download cover letter${anyway}`}
        </button>
        <button type="button" className="btn btn-secondary" onClick={onClose}>
          Close
        </button>
      </div>
    </div>
  );
}

function PackReview({
  jobId,
  download,
  onClose,
}: {
  jobId: string;
  download: Record<Kind, () => unknown>;
  onClose: () => void;
}) {
  const [data, setData] = useState<PackReviewData | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    jobsApi
      .getPackReview(jobId)
      .then(setData)
      .catch((err) => {
        toast.error(getErrorDetail(err) || "Could not load the review");
        onClose();
      });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jobId]);

  const act: Act = (itemId, action, text) => {
    setBusy(true);
    jobsApi
      .updatePackReview(jobId, itemId, action, text)
      .then(setData)
      .catch((err) => toast.error(getErrorDetail(err) || "Could not save that change"))
      .finally(() => setBusy(false));
  };

  return (
    // Stop the click here: the job window behind closes on any click that reaches it.
    <Overlay
      role="dialog"
      aria-modal="true"
      aria-labelledby="pack-review-title"
      zIndex={2000}
      onClick={(e) => e.stopPropagation()}
    >
      {data && (
        <PackReviewView
          data={data}
          busy={busy}
          onAct={act}
          onDownload={(kind) => void download[kind]()}
          onClose={onClose}
        />
      )}
    </Overlay>
  );
}

/** Downloads go through `gate`: with lines still to review, the review opens instead. */
export function usePackReview(jobId: string, download: Record<Kind, () => unknown>) {
  const [open, setOpen] = useState(false);
  const gate = async (kind: Kind) => {
    // If the check itself fails, the download reports the problem.
    const review = await jobsApi.getPackReview(jobId).catch(() => null);
    if (review?.pending) setOpen(true);
    else await download[kind]();
  };
  return {
    gate,
    openReview: () => setOpen(true),
    reviewModal: open ? (
      <PackReview jobId={jobId} download={download} onClose={() => setOpen(false)} />
    ) : null,
  };
}
