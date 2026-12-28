import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import toast from "react-hot-toast";
import { userApi } from "../../../api/index";
import { askConfirm } from "../../../components/askConfirm";
import { PREFERENCES_KEY } from "../../../utils/queryKeys";
import type { CalibrationFeedback } from "../../../types";

const CALIBRATION_KEY = ["calibration"] as const;

const DIRECTION = {
  "": "No direction",
  agreed: "About right",
  high: "Too high",
  low: "Too low",
  disputed: "Disputed",
} as const;

type ApiError = { response?: { data?: { detail?: string } } };
const reason = (e: unknown, fallback: string) => (e as ApiError).response?.data?.detail || fallback;

const day = (iso: string | null) => (iso ? new Date(iso).toLocaleDateString() : "");

export function RatingCalibration() {
  const queryClient = useQueryClient();
  const q = useQuery({ queryKey: CALIBRATION_KEY, queryFn: userApi.getCalibration });
  const reload = () => {
    queryClient.invalidateQueries({ queryKey: CALIBRATION_KEY });
    queryClient.invalidateQueries({ queryKey: PREFERENCES_KEY });
  };
  const remove = useMutation({
    mutationFn: (run: () => Promise<void>) => run(),
    onSuccess: () => toast.success("Deleted"),
    onError: (e) => toast.error(reason(e, "Could not delete. Try again.")),
    onSettled: reload,
  });
  const refresh = useMutation({
    mutationFn: userApi.regenerateCalibrationNotes,
    onSuccess: () => toast.success("Rules refreshed"),
    onError: () => toast.error("Could not refresh the rules. Check your credits and try again."),
    onSettled: reload,
  });
  const busy = remove.isPending || refresh.isPending;

  const confirmDelete = async (title: string, body: string, run: () => Promise<void>) => {
    if (await askConfirm({ title, body, yes: "Delete" })) remove.mutate(run);
  };

  const data = q.data;
  return (
    <div className="s2-row">
      <div className="s2-k">
        Rating calibration
        <small>Your rating feedback and the rules learned from it</small>
      </div>
      <div className="s2-v s2-wide">
        {q.isError ? (
          <p className="s2-error" role="alert">
            Could not load your feedback.{" "}
            <button type="button" className="btn btn-secondary" onClick={() => void q.refetch()}>
              Try again
            </button>
          </p>
        ) : !data ? (
          <p className="s2-note">Loading...</p>
        ) : (
          <>
            <h3>Rules</h3>
            {data.rules.length ? (
              <>
                <ul className="s2-cal" aria-label="Rules">
                  {data.rules.map((rule) => (
                    <li key={rule}>
                      <div>{rule}</div>
                      <button
                        type="button"
                        className="btn btn-secondary"
                        aria-label={`Delete rule: ${rule}`}
                        disabled={busy}
                        onClick={() =>
                          void confirmDelete(
                            "Delete this rule?",
                            `"${rule}" stops being used and is not learned again.`,
                            () => userApi.deleteCalibrationRules({ rule }),
                          )
                        }
                      >
                        Delete
                      </button>
                    </li>
                  ))}
                </ul>
                <p className="s2-note">{data.updated_at && `Updated ${day(data.updated_at)}`}</p>
                <button
                  type="button"
                  className="btn btn-secondary"
                  disabled={busy}
                  onClick={() =>
                    void confirmDelete(
                      "Delete all rules?",
                      "None of these rules will be used or learned again. Your feedback stays.",
                      () => userApi.deleteCalibrationRules({ all: true }),
                    )
                  }
                >
                  Delete all rules
                </button>
              </>
            ) : (
              <p className="s2-empty">
                No rules in use. They are learned once you have feedback on at least{" "}
                {data.min_feedback} ratings.
              </p>
            )}{" "}
            <button
              type="button"
              className="btn btn-secondary"
              disabled={busy || data.feedback.length < data.min_feedback}
              onClick={() => refresh.mutate()}
            >
              {refresh.isPending ? "Refreshing..." : "Refresh rules"}
            </button>
            <h3>Feedback</h3>
            {data.feedback.length ? (
              <ul className="s2-cal" aria-label="Feedback">
                {data.feedback.map((f) => (
                  <FeedbackRow
                    key={f.job_id}
                    f={f}
                    busy={busy}
                    onDelete={() =>
                      void confirmDelete(
                        "Delete this feedback?",
                        `Your feedback on ${f.title} is removed. The rules are cleared and rebuilt from what is left, which uses credits.`,
                        () => userApi.deleteCalibrationFeedback(f.job_id),
                      )
                    }
                  />
                ))}
              </ul>
            ) : (
              <p className="s2-empty">
                No feedback yet. Open a job and tell us if its score is right.
              </p>
            )}
          </>
        )}
      </div>
    </div>
  );
}

function FeedbackRow({
  f,
  busy,
  onDelete,
}: {
  f: CalibrationFeedback;
  busy: boolean;
  onDelete: () => void;
}) {
  return (
    <li>
      <div>
        <strong>{f.title}</strong>
        {f.company && `, ${f.company}`}
        <div className="s2-note">
          {[DIRECTION[f.direction], f.stars && `${f.stars}/5 stars`, day(f.created_at)]
            .filter(Boolean)
            .join(" · ")}
        </div>
        {f.comment && <div>{f.comment}</div>}
      </div>
      <button
        type="button"
        className="btn btn-secondary"
        aria-label={`Delete feedback on ${f.title}`}
        disabled={busy}
        onClick={onDelete}
      >
        Delete
      </button>
    </li>
  );
}
