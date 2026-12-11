import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { X } from "lucide-react";
import { announcementsApi } from "../api";

const COLORS: Record<string, [string, string, string]> = {
  downtime: ["var(--danger-bg)", "var(--danger-border)", "var(--danger, #b3261e)"],
  feature: ["var(--accent-light)", "var(--border)", "var(--accent)"],
  promo: ["var(--warning-bg)", "var(--warning-border)", "var(--warning)"],
  info: ["var(--bg-card)", "var(--border)", "var(--text-secondary)"],
};

export function AnnouncementBar() {
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ["announcements"],
    queryFn: announcementsApi.active,
    refetchInterval: 5 * 60 * 1000,
  });
  const a = q.data?.[0];
  if (!a) return null;
  const [bg, border, fg] = COLORS[a.kind] || COLORS.info;
  const dismiss = async () => {
    await announcementsApi.dismiss(a.id).catch(() => {});
    qc.invalidateQueries({ queryKey: ["announcements"] });
  };
  return (
    <div
      role="status"
      style={{
        display: "flex",
        gap: 12,
        alignItems: "center",
        padding: "8px var(--space-5)",
        background: bg,
        borderBottom: `1px solid ${border}`,
        fontSize: 14,
      }}
    >
      <span>
        <strong style={{ color: fg }}>{a.title}</strong> {a.body}{" "}
        {a.link_url &&
          (a.link_url.startsWith("/") ? (
            <Link to={a.link_url}>{a.link_label || "Learn more"}</Link>
          ) : (
            <a href={a.link_url} target="_blank" rel="noopener noreferrer">
              {a.link_label || "Learn more"}
            </a>
          ))}
      </span>
      <button
        className="btn btn-ghost"
        style={{ marginLeft: "auto" }}
        onClick={dismiss}
        aria-label="Dismiss"
      >
        <X size={14} />
      </button>
    </div>
  );
}
