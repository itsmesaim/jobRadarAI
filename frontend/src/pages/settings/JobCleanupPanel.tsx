import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import toast from "react-hot-toast";
import { AlertTriangle, Clock, FolderX, Star, Trash2 } from "lucide-react";
import { jobsApi } from "../../api/index";
import { Section } from "./Section";

type UserFilterType = "old" | "by_status" | "unrated";

const USER_CLEANUP_OPTIONS: {
  value: UserFilterType;
  label: string;
  desc: string;
  icon: React.ReactNode;
}[] = [
  {
    value: "old",
    label: "Old listings",
    desc: "Jobs crawled more than N days ago",
    icon: <Clock size={18} />,
  },
  {
    value: "by_status",
    label: "Terminal stages",
    desc: "REJECTED, OFFER, or APPLIED jobs you're done with",
    icon: <FolderX size={18} />,
  },
  {
    value: "unrated",
    label: "Unrated jobs",
    desc: "Jobs with no AI rating yet (reduces clutter)",
    icon: <Star size={18} />,
  },
];

const TERMINAL_STATUSES = ["REJECTED", "OFFER", "APPLIED"] as const;

export function JobCleanupSection() {
  const queryClient = useQueryClient();
  const [filterType, setFilterType] = useState<UserFilterType>("old");
  const [olderThanDays, setOlderThanDays] = useState<number | "">(30);
  const [selectedStatuses, setSelectedStatuses] = useState<string[]>(["REJECTED"]);
  const [preview, setPreview] = useState<number | null>(null);
  const [loading, setLoading] = useState(false);
  const [confirmed, setConfirmed] = useState(false);

  const resetPreview = () => {
    setPreview(null);
    setConfirmed(false);
  };

  const toggleStatus = (s: string) =>
    setSelectedStatuses((prev) => (prev.includes(s) ? prev.filter((x) => x !== s) : [...prev, s]));

  const buildReq = () => ({
    filter_type: filterType,
    older_than_days: filterType === "old" ? olderThanDays || 1 : undefined,
    statuses: filterType === "by_status" ? selectedStatuses : undefined,
  });

  const handlePreview = async () => {
    if (filterType === "by_status" && selectedStatuses.length === 0) {
      return toast.error("Select at least one status");
    }
    setLoading(true);
    resetPreview();
    try {
      const res = await jobsApi.previewCleanup(buildReq());
      setPreview(res.count);
    } catch {
      toast.error("Preview failed, try again");
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async () => {
    if (preview === null || !confirmed) return;
    setLoading(true);
    try {
      const res = await jobsApi.executeCleanup(buildReq());
      toast.success(`Removed ${res.deleted} job${res.deleted !== 1 ? "s" : ""}`);
      // The job list, the board and the counts must not keep showing what was just deleted.
      for (const key of ["jobs", "kanban", "crawl-status"]) {
        queryClient.invalidateQueries({ queryKey: [key] });
      }
      resetPreview();
    } catch {
      toast.error("Deletion failed");
    } finally {
      setLoading(false);
    }
  };

  return (
    <Section
      title="Clean up jobs"
      subtitle="Remove old or irrelevant jobs from your list. The auto-crawler may re-add them in the next scheduled run."
    >
      {/* Re-crawl warning */}
      <div
        style={{
          display: "flex",
          alignItems: "flex-start",
          gap: "var(--space-3)",
          padding: "10px 14px",
          borderRadius: "var(--radius-sm)",
          background: "var(--warning-bg)",
          border: "1px solid var(--warning-border)",
          marginBottom: "var(--space-4)",
        }}
      >
        <AlertTriangle size={14} style={{ color: "var(--warning)", flexShrink: 0, marginTop: 2 }} />
        <p
          style={{
            margin: 0,
            fontSize: "var(--text-xs)",
            color: "var(--text-secondary)",
            lineHeight: 1.5,
          }}
        >
          Deleted jobs may reappear after the next auto-crawl if they're still live on job boards.
          This only removes them from your list, not the source.
        </p>
      </div>

      {/* Option cards */}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fill, minmax(150px, 1fr))",
          gap: "var(--space-2)",
          marginBottom: "var(--space-4)",
        }}
      >
        {USER_CLEANUP_OPTIONS.map((opt) => {
          const active = filterType === opt.value;
          return (
            <button
              key={opt.value}
              type="button"
              onClick={() => {
                setFilterType(opt.value);
                resetPreview();
              }}
              style={{
                padding: "12px 14px",
                borderRadius: "var(--radius)",
                border: `1.5px solid ${active ? "var(--accent)" : "var(--border)"}`,
                background: active ? "var(--accent-light)" : "var(--bg-secondary)",
                cursor: "pointer",
                textAlign: "left",
                transition: "all 0.15s",
              }}
            >
              <div
                style={{
                  color: active ? "var(--accent)" : "var(--text-muted)",
                  marginBottom: "var(--space-2)",
                }}
              >
                {opt.icon}
              </div>
              <div
                style={{
                  fontSize: "var(--text-sm)",
                  fontWeight: 600,
                  color: active ? "var(--accent)" : "var(--text)",
                  marginBottom: 2,
                }}
              >
                {opt.label}
              </div>
              <div
                style={{
                  fontSize: "var(--text-xs)",
                  color: "var(--text-muted)",
                  lineHeight: 1.4,
                }}
              >
                {opt.desc}
              </div>
            </button>
          );
        })}
      </div>

      {/* Config for selected filter */}
      {filterType === "old" && (
        <div
          style={{
            display: "flex",
            alignItems: "center",
            gap: "var(--space-3)",
            marginBottom: "var(--space-4)",
          }}
        >
          <span style={{ fontSize: "var(--text-sm)", color: "var(--text-secondary)" }}>
            Older than
          </span>
          <input
            type="number"
            value={olderThanDays}
            min={1}
            onChange={(e) => {
              setOlderThanDays(e.target.value === "" ? "" : parseInt(e.target.value, 10));
              resetPreview();
            }}
            onBlur={() => olderThanDays === "" && setOlderThanDays(1)}
            className="input"
            style={{ maxWidth: 80, textAlign: "center" }}
          />
          <span style={{ fontSize: "var(--text-sm)", color: "var(--text-secondary)" }}>days</span>
        </div>
      )}

      {filterType === "by_status" && (
        <div style={{ marginBottom: "var(--space-4)" }}>
          <p
            style={{
              margin: "0 0 8px",
              fontSize: "var(--text-xs)",
              color: "var(--text-muted)",
            }}
          >
            Include these stages:
          </p>
          <div style={{ display: "flex", gap: "var(--space-2)", flexWrap: "wrap" }}>
            {TERMINAL_STATUSES.map((s) => {
              const checked = selectedStatuses.includes(s);
              return (
                <button
                  key={s}
                  type="button"
                  onClick={() => {
                    toggleStatus(s);
                    resetPreview();
                  }}
                  style={{
                    padding: "5px 14px",
                    borderRadius: "var(--radius-pill)",
                    border: checked ? "1.5px solid var(--accent)" : "1px solid var(--border)",
                    background: checked ? "var(--accent-light)" : "var(--bg-secondary)",
                    color: checked ? "var(--accent)" : "var(--text-secondary)",
                    fontSize: "var(--text-xs)",
                    fontWeight: checked ? 600 : 400,
                    cursor: "pointer",
                    transition: "all 0.15s",
                  }}
                >
                  {s}
                </button>
              );
            })}
          </div>
        </div>
      )}

      {/* Preview + confirm */}
      <div
        style={{
          display: "flex",
          alignItems: "center",
          gap: "var(--space-3)",
          flexWrap: "wrap",
        }}
      >
        <button
          type="button"
          onClick={handlePreview}
          disabled={loading}
          className="btn btn-secondary"
          style={{ fontSize: "var(--text-sm)" }}
        >
          {loading && preview === null ? "Checking..." : "Preview count"}
        </button>

        {preview !== null && (
          <span
            style={{
              display: "flex",
              alignItems: "center",
              gap: "var(--space-2)",
              padding: "6px 12px",
              borderRadius: "var(--radius-sm)",
              background: preview > 0 ? "var(--warning-bg)" : "var(--success-bg)",
              border: `1px solid ${preview > 0 ? "var(--warning-border)" : "var(--success-border)"}`,
              fontSize: "var(--text-sm)",
              fontWeight: 600,
              color: preview > 0 ? "var(--warning)" : "var(--success)",
            }}
          >
            {preview === 0
              ? "No jobs match"
              : `${preview} job${preview !== 1 ? "s" : ""} will be removed`}
          </span>
        )}
      </div>

      {preview !== null && preview > 0 && (
        <div style={{ marginTop: "var(--space-4)" }}>
          <label
            style={{
              display: "flex",
              alignItems: "flex-start",
              gap: "var(--space-3)",
              cursor: "pointer",
              padding: "12px 14px",
              borderRadius: "var(--radius-sm)",
              border: `1px solid ${confirmed ? "var(--danger)" : "var(--border)"}`,
              background: confirmed ? "var(--danger-bg)" : "var(--bg-secondary)",
              marginBottom: "var(--space-3)",
              transition: "all 0.15s",
            }}
          >
            <input
              type="checkbox"
              checked={confirmed}
              onChange={(e) => setConfirmed(e.target.checked)}
              style={{ marginTop: 3, accentColor: "var(--danger)" }}
            />
            <span style={{ fontSize: "var(--text-sm)", color: "var(--text)", lineHeight: 1.5 }}>
              I understand these {preview} jobs will be permanently deleted. They may reappear after
              the next crawl.
            </span>
          </label>

          {confirmed && (
            <button
              type="button"
              onClick={handleDelete}
              disabled={loading}
              className="btn btn-danger"
              style={{ fontSize: "var(--text-sm)", gap: "var(--space-2)" }}
            >
              <Trash2 size={13} />
              {loading ? "Deleting..." : `Delete ${preview} jobs`}
            </button>
          )}
        </div>
      )}
    </Section>
  );
}
