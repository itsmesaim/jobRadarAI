import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { FileText } from "lucide-react";
import { userApi } from "../../api/index";
import { CV_TEMPLATE_PRESETS } from "./constants";

export function TemplatePicker({
  selected,
  onSelect,
}: {
  selected: string;
  onSelect: (id: string) => void;
}) {
  const { data } = useQuery({ queryKey: ["cv-templates"], queryFn: userApi.getCvTemplates });
  const [shown, setShown] = useState(selected);
  const {
    data: prev,
    isFetching,
    error,
    refetch,
  } = useQuery({
    queryKey: ["cv-preview", shown],
    retry: false,
    queryFn: () => userApi.getCvPreview(shown),
    staleTime: 5 * 60_000,
  });
  const templates = data?.templates ?? [];
  return (
    <div style={{ marginBottom: 14 }}>
      <div style={{ display: "flex", flexWrap: "wrap", gap: 8, marginBottom: 10 }}>
        {templates.map((t) => (
          <button
            key={t.id}
            type="button"
            className={`btn ${shown === t.id ? "btn-primary" : "btn-secondary"}`}
            title={t.blurb}
            onClick={() => setShown(t.id)}
          >
            <FileText size={14} /> {t.label}
            {selected === t.id ? " (in use)" : ""}
          </button>
        ))}
      </div>
      <p style={{ fontSize: "var(--text-xs)", color: "var(--text-muted)", marginBottom: 8 }}>
        {templates.find((t) => t.id === shown)?.blurb} Single column, real text, standard headings:
        readable by applicant tracking systems.
        {prev?.sample ? " Preview uses sample data until you upload a CV." : ""}
      </p>
      <div
        style={{
          border: "1px solid var(--border)",
          borderRadius: "var(--radius-md)",
          background: "#fff",
          minHeight: 160,
          opacity: isFetching ? 0.5 : 1,
        }}
      >
        {!prev && (
          <div style={{ padding: 16, color: "#444", fontSize: "var(--text-sm)" }}>
            {error && !isFetching ? (
              <>
                <p style={{ marginBottom: 8 }}>{(error as Error).message}</p>
                <button type="button" className="btn btn-secondary" onClick={() => refetch()}>
                  Try again
                </button>
              </>
            ) : (
              "Drawing your preview..."
            )}
          </div>
        )}
        {prev && (
          <img
            src={prev.url}
            alt={`${shown} CV preview`}
            style={{ width: "100%", display: "block" }}
          />
        )}
      </div>
      <button
        type="button"
        className="btn btn-primary"
        style={{ marginTop: 10 }}
        disabled={selected === shown}
        onClick={() => onSelect(shown)}
      >
        {selected === shown ? "Using this template" : "Use this template"}
      </button>
      {data?.has_custom && (
        <p style={{ fontSize: "var(--text-xs)", color: "var(--text-muted)", marginTop: 8 }}>
          Your own template ({data.custom_name || "custom"}) is saved and overrides these.
        </p>
      )}
    </div>
  );
}
