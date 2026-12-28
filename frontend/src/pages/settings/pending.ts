import { createContext, useContext, useEffect, useId, useRef } from "react";

/** Finishes input that is not in the draft yet. False: it was refused, do not save. */
export type Flush = () => Promise<boolean>;

export const PendingContext = createContext<((id: string, flush: Flush | null) => void) | null>(
  null,
);

/** Inside a settings row: while `active` (text typed but not added, or an entry still being
 *  checked), Save is on and runs `flush` first. */
export function usePending(active: boolean, flush: Flush) {
  const register = useContext(PendingContext);
  const id = useId();
  const latest = useRef(flush);
  latest.current = flush;
  useEffect(() => {
    register?.(id, active ? () => latest.current() : null);
    return () => register?.(id, null);
  }, [register, id, active]);
}
