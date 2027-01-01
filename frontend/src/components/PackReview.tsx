import { useEffect, useState } from "react";
import toast from "react-hot-toast";
import { jobsApi } from "../api/index";
import { getErrorDetail } from "../api/client";
import { Overlay } from "./Modal";
import type { PackReviewAction, PackReviewData, PackReviewItem } from "../types";

type Kind = "cv" | "cover";
type Act = (itemId: string, action: PackReviewAction, text?: string) => void;

// A Record, so a new source without a name here fails the type check.
const FROM: Record<PackReviewItem["sources"][number]["from"], string> = {
  cv: "Your CV",
  job: "Job posting",
  about: "About you",
  note: "Your note",
};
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
          {item.confirm && (
            <p role="note" style={{ margin: 0 }}>
              <strong>This comes from your note, not your CV.</strong> Confirm it only if it is
              true.
            </p>
          )}
        </div>
      </div>
      <div style={row}>
        {draft === null ? (
          <>
            {button(
              item.confirm ? "Confirm" : "Accept",
              () => onAct(item.id, "accept"),
              item.state === "pending",
            )}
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

/** The button text: "Preparing PDF..." on the one being made, the usual text otherwise. */
export function downloadLabel(downloading: Kind | null, kind: Kind, idle: string) {
  return downloading === kind ? "Preparing PDF..." : idle;
}

/** Added to a download button while a PDF is being made: clearly grey, not a faded blue. */
export function preparingClass(downloading: Kind | null) {
  return downloading ? " is-preparing" : "";
}

export const PREPARING_NOTE = "Preparing your PDF, this can take a moment.";

export function PreparingNote({ downloading }: { downloading: Kind | null }) {
  return downloading ? (
    <span role="status" className="preparing-note">
      {PREPARING_NOTE}
    </span>
  ) : null;
}

export function PackReviewView({
  data,
  busy,
  downloading = null,
  onAct,
  onDownload,
  onClose,
}: {
  data: PackReviewData;
  busy: boolean;
  downloading?: Kind | null;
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
        {data.pending > (data.unconfirmed ?? 0) && (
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
          className={`btn btn-primary${preparingClass(downloading)}`}
          disabled={busy || downloading !== null}
          onClick={() => onDownload("cv")}
        >
          {downloadLabel(downloading, "cv", `Download CV${anyway}`)}
        </button>
        <button
          type="button"
          className={`btn btn-primary${preparingClass(downloading)}`}
          disabled={busy || downloading !== null}
          onClick={() => onDownload("cover")}
        >
          {downloadLabel(downloading, "cover", `Download cover letter${anyway}`)}
        </button>
        <button type="button" className="btn btn-secondary" onClick={onClose}>
          Close
        </button>
        <PreparingNote downloading={downloading} />
      </div>
    </div>
  );
}

function PackReview({
  jobId,
  download,
  downloading,
  onClose,
}: {
  jobId: string;
  download: (kind: Kind) => unknown;
  downloading: Kind | null;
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
      onEscape={onClose}
      onClick={(e) => e.stopPropagation()}
    >
      {data && (
        <PackReviewView
          data={data}
          busy={busy}
          downloading={downloading}
          onAct={act}
          onDownload={(kind) => void download(kind)}
          onClose={onClose}
        />
      )}
    </Overlay>
  );
}

/** True when the review screen should open before this download: lines are still to review
 *  and the user has not downloaded from the screen for this pack yet (stored on the server
 *  with the pack, so it survives a reload; a rebuilt pack starts over). A claim only the
 *  user's note makes opens it every time until it is confirmed, edited or removed. */
export function needsReview(
  review: { pending: number; unconfirmed?: number; seen?: boolean } | null,
) {
  return !!review && (!!review.unconfirmed || (review.pending > 0 && !review.seen));
}

/** Downloads go through `gate`: with lines still to review, the review opens instead.
 *  `downloading` is set from the click until the file is saved or fails, so a second click
 *  cannot start a second PDF. */
export function usePackReview(jobId: string, download: Record<Kind, () => unknown>) {
  const [open, setOpen] = useState(false);
  const [downloading, setDownloading] = useState<Kind | null>(null);
  const run = async (kind: Kind) => {
    if (downloading) return;
    setDownloading(kind);
    try {
      // Downloading from the review counts as having seen it. A failure here must not block.
      await jobsApi.markPackReviewSeen(jobId).catch(() => {});
      await download[kind]();
    } finally {
      setDownloading(null);
    }
  };
  const gate = async (kind: Kind) => {
    if (downloading) return;
    setDownloading(kind);
    try {
      // If the check itself fails, the download reports the problem.
      const review = await jobsApi.getPackReview(jobId).catch(() => null);
      if (needsReview(review)) setOpen(true);
      else await download[kind]();
    } finally {
      setDownloading(null);
    }
  };
  return {
    gate,
    downloading,
    openReview: () => setOpen(true),
    reviewModal: open ? (
      <PackReview
        jobId={jobId}
        download={run}
        downloading={downloading}
        onClose={() => setOpen(false)}
      />
    ) : null,
  };
}
