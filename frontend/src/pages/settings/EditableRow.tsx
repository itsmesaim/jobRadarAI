import type { ReactNode } from "react";
import { useReportDirty } from "./LeaveGuard";
import { PendingContext } from "./pending";
import { useRowDraft } from "./useRowDraft";

/** One setting: its saved value, an Edit button, and when editing its own Save and Cancel.
 *  `source` holds only this row's fields. `onSave` gets the edited copy of them. */
export function EditableRow<T extends object>({
  id,
  label,
  hint,
  tourId,
  summary,
  emptyText,
  source,
  onSave,
  editLabel = "Edit",
  validate,
  keepDraft,
  children,
}: {
  id: string;
  label: string;
  hint?: string;
  tourId?: string;
  /** The saved value, shown while not editing. Null or empty shows `emptyText`. */
  summary: ReactNode;
  emptyText?: string;
  source: T;
  onSave: (draft: T) => Promise<unknown>;
  editLabel?: string;
  /** A problem with the edited values, shown under the form. Save stays off while there is one. */
  validate?: (draft: T) => string | null;
  /** For free text only, never passwords: keeps an unsaved edit in this tab. */
  keepDraft?: boolean;
  children: (edit: { draft: T; update: (patch: Partial<T>) => void }) => ReactNode;
}) {
  const row = useRowDraft(source, onSave, keepDraft ? `row:${id}` : undefined);
  useReportDirty(`row:${id}`, row.changed);
  const problem = row.draft && validate ? validate(row.draft) : null;
  const empty = summary === null || summary === undefined || summary === "";

  return (
    <div className={`s2-row${row.editing ? " is-editing" : ""}`} data-tour={tourId}>
      <div className="s2-k">
        {label}
        {hint && <small>{hint}</small>}
      </div>
      {!row.editing && (
        <div className="s2-v">
          {empty ? <span className="s2-empty">{emptyText ?? "Not set"}</span> : summary}
        </div>
      )}
      {!row.editing && (
        <button type="button" className="btn btn-secondary" onClick={row.open}>
          {empty && emptyText ? "Answer" : editLabel}
        </button>
      )}
      {row.editing && row.draft && (
        <form
          className="s2-form"
          onSubmit={(e) => {
            e.preventDefault();
            void row.submit();
          }}
        >
          <PendingContext.Provider value={row.register}>
            {children({ draft: row.draft, update: row.update })}
          </PendingContext.Provider>
          {(problem || row.error) && (
            <p role="alert" className="s2-error">
              {problem || row.error}
            </p>
          )}
          <div className="s2-actions">
            <button
              type="submit"
              className="btn btn-primary"
              disabled={row.saving || !row.changed || !!problem}
            >
              {row.saving ? "Saving..." : "Save"}
            </button>
            <button type="button" className="btn btn-secondary" onClick={row.cancel}>
              Cancel
            </button>
          </div>
        </form>
      )}
    </div>
  );
}
