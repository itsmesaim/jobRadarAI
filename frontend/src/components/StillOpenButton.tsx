import { useMutation, useQueryClient } from "@tanstack/react-query";
import toast from "react-hot-toast";
import { jobsApi } from "../api";
import { closingBadge } from "../utils/closing";
import type { Job } from "../types";

/** Undo for a job wrongly marked closed. Renders nothing unless the card says "Closed". */
export function StillOpenButton({
  job,
}: {
  job: Pick<Job, "id" | "closes_at" | "listing_closed">;
}) {
  const qc = useQueryClient();
  const undo = useMutation({
    mutationFn: () => jobsApi.stillOpen(job.id),
    onSuccess: () => {
      toast.success("Marked as still open");
      qc.invalidateQueries();
    },
    onError: () => toast.error("Could not update the job"),
  });
  if (closingBadge(job.closes_at, job.listing_closed)?.label !== "Closed") return null;
  return (
    <button
      type="button"
      className="dn-link"
      style={{ fontSize: "var(--text-xs)" }}
      disabled={undo.isPending}
      onClick={(e) => {
        e.stopPropagation();
        undo.mutate();
      }}
    >
      Still open
    </button>
  );
}
