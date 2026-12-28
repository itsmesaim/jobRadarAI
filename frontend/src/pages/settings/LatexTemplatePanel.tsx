import { useMutation } from "@tanstack/react-query";
import { Loader } from "lucide-react";
import { userApi } from "../../api/index";
import { getErrorDetail } from "../../api/client";
import { useRef } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import toast from "react-hot-toast";
import { Download, FileText, Trash2, Upload } from "lucide-react";
import { Section } from "./Section";

export function LatexTemplateSection() {
  const queryClient = useQueryClient();
  const fileRef = useRef<HTMLInputElement>(null);
  const { data, isLoading } = useQuery({
    queryKey: ["cv-latex-template"],
    queryFn: userApi.getCvLatexTemplate,
  });
  const uploadMut = useMutation({
    mutationFn: (file: File) => userApi.uploadCvLatexTemplate(file),
    onSuccess: (res) => {
      toast.success(`Saved ${res.name}`);
      queryClient.invalidateQueries({ queryKey: ["cv-latex-template"] });
    },
    onError: (err: unknown) => {
      toast.error(getErrorDetail(err) || "Could not save template");
    },
  });
  const deleteMut = useMutation({
    mutationFn: () => userApi.deleteCvLatexTemplate(),
    onSuccess: () => {
      toast.success("Custom template removed - using built-in presets again");
      queryClient.invalidateQueries({ queryKey: ["cv-latex-template"] });
    },
    onError: () => toast.error("Could not delete template"),
  });

  return (
    <Section
      title="Your LaTeX template"
      subtitle="Bring your own .tex. We fill the placeholders from your CV. Download the sample first."
    >
      <p
        style={{ fontSize: 13, color: "var(--text-secondary)", marginBottom: 12, lineHeight: 1.5 }}
      >
        Required placeholders include <code>NAME_PLACEHOLDER</code>,{" "}
        <code>{"{{{SUMMARY_PLACEHOLDER}}}"}</code>, and{" "}
        <code>{"{{{EXPERIENCE_PLACEHOLDER}}}"}</code>. Shell-escape commands are blocked.
      </p>
      <div style={{ display: "flex", flexWrap: "wrap", gap: 8, marginBottom: 12 }}>
        <button
          type="button"
          className="btn btn-secondary"
          onClick={() => void userApi.downloadCvLatexSample()}
        >
          <Download size={14} /> Download sample .tex
        </button>
        <button
          type="button"
          className="btn btn-primary"
          disabled={uploadMut.isPending}
          onClick={() => fileRef.current?.click()}
        >
          {uploadMut.isPending ? (
            <Loader size={14} className="animate-spin" />
          ) : (
            <Upload size={14} />
          )}
          Upload .tex
        </button>
        {data?.has_custom && (
          <button
            type="button"
            className="btn btn-ghost"
            disabled={deleteMut.isPending}
            onClick={() => {
              if (window.confirm("Remove your custom LaTeX template?")) deleteMut.mutate();
            }}
          >
            <Trash2 size={14} /> Delete custom template
          </button>
        )}
      </div>
      <input
        ref={fileRef}
        type="file"
        accept=".tex,text/x-tex,application/x-tex,text/plain"
        hidden
        onChange={(e) => {
          const f = e.target.files?.[0];
          e.target.value = "";
          if (f) uploadMut.mutate(f);
        }}
      />
      {isLoading ? (
        <p style={{ color: "var(--text-muted)", fontSize: 13 }}>Loading…</p>
      ) : data?.has_custom ? (
        <div
          style={{
            padding: 12,
            borderRadius: "var(--radius)",
            border: "1px solid var(--border)",
            background: "var(--bg-secondary)",
            fontSize: 13,
          }}
        >
          <strong>{data.name || "custom.tex"}</strong>
          {data.error && (
            <p role="alert" style={{ color: "var(--danger)", margin: "6px 0 0" }}>
              Not in use, your CV is built with a built-in template. {data.error}
            </p>
          )}
          <pre
            style={{
              margin: "8px 0 0",
              fontSize: 11,
              whiteSpace: "pre-wrap",
              color: "var(--text-muted)",
              maxHeight: 120,
              overflow: "auto",
            }}
          >
            {data.preview}
          </pre>
        </div>
      ) : (
        <p style={{ fontSize: 13, color: "var(--text-muted)", margin: 0 }}>
          No custom template yet - built-in Slate / Classic / Compact / Technical are used.
        </p>
      )}
    </Section>
  );
}
