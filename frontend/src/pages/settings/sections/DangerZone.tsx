import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import toast from "react-hot-toast";
import { cvApi } from "../../../api/index";
import { askConfirm } from "../../../components/askConfirm";
import { APP_NAME } from "../../../config";
import { PREFERENCES_KEY, refreshCv } from "../../../utils/queryKeys";
import { DeleteAccountDialog } from "../DeleteAccountDialog";
import { ResetDataDialog } from "../ResetDataDialog";

/** Delete CV only, Reset my data, and Delete account. Each needs an explicit confirmation. */
export function DangerZone() {
  const queryClient = useQueryClient();
  const [dialog, setDialog] = useState(false);
  const [reset, setReset] = useState(false);
  const { data: cv } = useQuery({ queryKey: ["cv"], queryFn: cvApi.get, retry: false });
  const deleteCv = useMutation({
    mutationFn: cvApi.delete,
    onSuccess: () => {
      for (const key of [
        PREFERENCES_KEY,
        ["jobs"],
        ["kanban"],
        ["crawl-status"],
        ["data-summary"],
      ]) {
        queryClient.invalidateQueries({ queryKey: key });
      }
      refreshCv(queryClient);
      toast.success("CV deleted from our servers");
    },
    onError: () => toast.error("Failed to delete CV"),
  });
  return (
    <div className="s2-card s2-danger">
      <h2>Danger zone</h2>
      <div className="s2-row">
        <div className="s2-k">
          Delete CV only<small>Your jobs and account stay. You can upload again.</small>
        </div>
        <div className="s2-v" />
        <button
          type="button"
          className="btn s2-btn-danger-outline"
          disabled={!cv || deleteCv.isPending}
          onClick={async () => {
            const yes = await askConfirm({
              title: "Delete your CV?",
              body: `Your CV and the tailored CVs built from it are removed from ${APP_NAME}. You can upload again later.`,
              yes: "Delete CV",
            });
            if (yes) deleteCv.mutate();
          }}
        >
          {deleteCv.isPending ? "Deleting..." : "Delete CV"}
        </button>
      </div>
      <div className="s2-row">
        <div className="s2-k">
          Reset my data<small>Start again. Your account and credits stay.</small>
        </div>
        <div className="s2-v" />
        <button type="button" className="btn s2-btn-danger-outline" onClick={() => setReset(true)}>
          Reset
        </button>
      </div>
      <div className="s2-row">
        <div className="s2-k">
          Delete account and all data<small>This cannot be undone.</small>
        </div>
        <div className="s2-v" />
        <button type="button" className="btn btn-danger" onClick={() => setDialog(true)}>
          Delete account
        </button>
      </div>
      {dialog && <DeleteAccountDialog onClose={() => setDialog(false)} />}
      {reset && <ResetDataDialog onClose={() => setReset(false)} />}
    </div>
  );
}
