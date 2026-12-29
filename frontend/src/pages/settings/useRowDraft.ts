import { useCallback, useRef, useState } from "react";
import type { Flush } from "./pending";
import { loadDraft, saveDraft } from "../../utils/drafts";

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

/** The server's message for a failed save, else the error's own text. */
export function errorText(e: unknown): string {
  const err = e as { response?: { data?: { detail?: unknown } }; message?: string };
  const detail = err.response?.data?.detail;
  return typeof detail === "string" ? detail : err.message || "Could not save";
}

/** Edit state for one row. `source` is the saved value; `draft` is null until Edit is
 *  clicked. Nothing is saved until `submit`; `cancel` drops the draft, so the row shows
 *  the saved value again. */
export function useRowDraft<T extends object>(
  source: T,
  save: (draft: T) => Promise<unknown>,
  /** Name to keep the unsaved edit under, so it survives an expired login. */
  keep?: string,
) {
  const [draft, setDraft] = useState<T | null>(() => (keep ? loadDraft<T>(keep) : null));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [hasPending, setHasPending] = useState(false);
  // The draft as of now: a flush changes it and Save must send that, not the last render's.
  const latest = useRef<T | null>(draft);
  const pending = useRef(new Map<string, Flush>());

  const set = useCallback(
    (next: T | null) => {
      latest.current = next;
      setDraft(next);
      if (keep) saveDraft(keep, next);
    },
    [keep],
  );
  const register = useCallback((id: string, flush: Flush | null) => {
    if (flush) pending.current.set(id, flush);
    else pending.current.delete(id);
    setHasPending(pending.current.size > 0);
  }, []);
  const open = useCallback(() => {
    setError("");
    set(JSON.parse(JSON.stringify(source)) as T);
  }, [source, set]);
  const cancel = useCallback(() => {
    setError("");
    set(null);
  }, [set]);
  const update = useCallback(
    (patch: Partial<T>) => {
      if (latest.current) set({ ...latest.current, ...patch });
    },
    [set],
  );
  const submit = useCallback(async () => {
    if (!latest.current || saving) return;
    setSaving(true);
    setError("");
    try {
      for (const flush of [...pending.current.values()]) if (!(await flush())) return;
      if (!latest.current) return; // cancelled while waiting
      await save(latest.current);
      set(null);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setSaving(false);
    }
  }, [saving, save, set]);

  return {
    editing: draft !== null,
    draft,
    /** Edited and different from what is saved. */
    changed: draft !== null && (hasPending || !same(draft, source)),
    register,
    saving,
    error,
    open,
    cancel,
    update,
    submit,
  };
}
