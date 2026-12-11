import type { ApplyPackAts } from "../types";

/** Private notes: what the job wants that the CV does not show. Never part of the letter or its PDF. */
export function GapsPrep({ ats }: { ats: Pick<ApplyPackAts, "gaps_and_prep"> }) {
  const gaps = (ats.gaps_and_prep || []).filter((g) => g.trim());
  if (!gaps.length) return null;
  return (
    <section className="kc" aria-label="Gaps and prep">
      <div className="kc-title">Gaps and prep</div>
      <div className="kc-sub">Only you see this. It is not in your cover letter.</div>
      <ul className="kc-gaps">
        {gaps.map((g, i) => (
          <li key={i}>{g}</li>
        ))}
      </ul>
    </section>
  );
}
