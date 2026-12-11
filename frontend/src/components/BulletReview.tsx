import type { ApplyPackAts } from "../types";

/** Each tailored bullet traced to its CV source; only risky ones are listed. */
export function BulletReview({ ats }: { ats: ApplyPackAts }) {
  const r = ats.bullet_review;
  if (!r || r.summary.total === 0) return null;
  const risky = r.bullets.filter((b) => b.flags.length > 0);
  const s = r.summary;
  return (
    <details className="br" open={risky.length > 0}>
      <summary>
        <strong>Bullet check</strong>
        <span className="br-sum">
          {s.total} bullets: {s.verbatim} kept as written, {s.reworded} reworded,{" "}
          {s.flagged === 0 ? "none need a look" : `${s.flagged} to check`}
        </span>
      </summary>
      {risky.map((b, i) => (
        <div className="br-item" key={i}>
          <div className="br-co">{b.company}</div>
          <p className="br-new">{b.text}</p>
          {b.source && <p className="br-old">Your CV: {b.source}</p>}
          <ul>
            {b.flags.map((f) => (
              <li key={f}>{f}</li>
            ))}
          </ul>
        </div>
      ))}
    </details>
  );
}
