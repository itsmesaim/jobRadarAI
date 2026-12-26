import { useCallback, useState } from "react";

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
export function useRowDraft<T extends object>(source: T, save: (draft: T) => Promise<unknown>) {
  const [draft, setDraft] = useState<T | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  const open = useCallback(() => {
    setError("");
    setDraft(JSON.parse(JSON.stringify(source)) as T);
  }, [source]);
  const cancel = useCallback(() => {
    setError("");
    setDraft(null);
  }, []);
  const update = useCallback(
    (patch: Partial<T>) => setDraft((d) => (d ? { ...d, ...patch } : d)),
    [],
  );
  const submit = useCallback(async () => {
    if (!draft || saving) return;
    setSaving(true);
    setError("");
    try {
      await save(draft);
      setDraft(null);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setSaving(false);
    }
  }, [draft, saving, save]);

  return {
    editing: draft !== null,
    draft,
    /** Edited and different from what is saved. */
    changed: draft !== null && !same(draft, source),
    saving,
    error,
    open,
    cancel,
    update,
    submit,
  };
}
