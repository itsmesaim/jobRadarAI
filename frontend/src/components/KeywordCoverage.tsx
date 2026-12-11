import type { ApplyPackAts } from "../types";

/** Measured share of the job's key terms found in the final CV and letter. */
export function KeywordCoverage({ ats }: { ats: ApplyPackAts }) {
  const c = ats.coverage;
  if (!c || c.combined_pct == null) return null;
  const tone =
    c.combined_pct >= 70
      ? "var(--accent)"
      : c.combined_pct >= 40
        ? "var(--warning)"
        : "var(--danger, #c0392b)";
  return (
    <section className="kc" aria-label="Keyword coverage">
      <div className="kc-head">
        <strong className="kc-pct" style={{ color: tone }}>
          {c.combined_pct}%
        </strong>
        <div>
          <div className="kc-title">Keyword coverage</div>
          <div className="kc-sub">
            of the job's key terms appear in your CV or letter
            {c.draft_pct != null && c.draft_pct !== c.combined_pct
              ? ` (first draft: ${c.draft_pct}%)`
              : ""}
          </div>
        </div>
      </div>
      <div className="kc-track" aria-hidden="true">
        <div style={{ width: `${c.combined_pct}%`, background: tone }} />
      </div>
      <div className="kc-split">
        CV {c.cv_pct}% · Letter {c.letter_pct}%
      </div>
      {c.missed_but_in_master.length > 0 && (
        <p className="kc-note">
          <strong>You have these, but the text leaves them out:</strong>{" "}
          {c.missed_but_in_master.join(", ")}. Regenerate with a note to include them.
        </p>
      )}
      {c.true_gaps.length > 0 && (
        <p className="kc-note">
          <strong>Not in your CV:</strong> {c.true_gaps.join(", ")}. We never add skills you do not
          have.
        </p>
      )}
    </section>
  );
}
