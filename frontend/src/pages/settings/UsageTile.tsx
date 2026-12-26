import type { ReactNode } from "react";
import { fmtCredits } from "../../utils/credits";

export function UsageTile(props: {
  icon: React.ReactNode;
  label: string;
  unlimited?: boolean;
  uncapped?: boolean;
  used: number;
  limit: number;
  left: string;
}) {
  const open = props.unlimited || props.uncapped || props.limit <= 0;
  const pct = open ? 0 : Math.min(100, Math.round((props.used / props.limit) * 100));
  return (
    <div className="settings-usage-card">
      <span className="settings-usage-label">
        {props.icon} {props.label}
      </span>
      <strong>{props.unlimited ? "Unlimited" : props.uncapped ? "Not capped" : props.left}</strong>
      {!open && (
        <div
          className="settings-usage-bar"
          role="progressbar"
          aria-valuenow={pct}
          aria-valuemin={0}
          aria-valuemax={100}
        >
          <span className={pct >= 90 ? "is-high" : ""} style={{ width: `${pct}%` }} />
        </div>
      )}
    </div>
  );
}
