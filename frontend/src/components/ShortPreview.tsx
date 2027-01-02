import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import toast from "react-hot-toast";
import { jobsApi } from "../api";
import { safeHttpUrl } from "../utils/jobLabels";
import type { Job } from "../types";

/** For a job we only hold a teaser of: say so, link the listing, take the full text. */
export function ShortPreview({ job }: { job: Job }) {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const save = useMutation({
    mutationFn: () => jobsApi.pasteDescription(job.id, text),
    onSuccess: () => {
      toast.success("Description saved. You can score this job now.");
      for (const key of [["job-detail", job.id], ["jobs"], ["crawl-status"]])
        queryClient.invalidateQueries({ queryKey: key });
    },
    onError: () => toast.error("Paste the whole job description, not a preview."),
  });
  const url = safeHttpUrl(job.url);

  return (
    <div className="card" style={{ marginBottom: "var(--space-3)" }}>
      <p style={{ margin: "0 0 var(--space-2)" }}>
        <strong>
          {job.short_preview === false
            ? "This post says too little to work with."
            : "Short preview only."}
        </strong>{" "}
        {url && (
          <a href={url} target="_blank" rel="noopener noreferrer">
            Original listing
          </a>
        )}
      </p>
      {open ? (
        <>
          <textarea
            className="input"
            aria-label="Full job description"
            rows={8}
            maxLength={40000}
            value={text}
            onChange={(e) => setText(e.target.value)}
          />
          <button
            type="button"
            className="btn btn-primary"
            disabled={save.isPending || !text.trim()}
            onClick={() => save.mutate()}
          >
            Save description
          </button>
        </>
      ) : (
        <button type="button" className="btn btn-secondary" onClick={() => setOpen(true)}>
          Paste the full description
        </button>
      )}
    </div>
  );
}
