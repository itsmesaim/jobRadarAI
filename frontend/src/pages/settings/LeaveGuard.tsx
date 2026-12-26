import { createContext, useContext, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { askConfirm } from "../../components/askConfirm";

type Guard = { setDirty: (id: string, dirty: boolean) => void };
const Ctx = createContext<Guard | null>(null);

/** Warns before leaving while any registered row has unsaved edits: closing or reloading the
 *  tab, and clicking a link inside the app. (The browser Back button cannot be intercepted
 *  with BrowserRouter; that needs a data router.) */
export function LeaveGuardProvider({ children }: { children: ReactNode }) {
  const [dirtyIds, setDirtyIds] = useState<Set<string>>(new Set());
  const navigate = useNavigate();
  const dirty = dirtyIds.size > 0;
  const dirtyRef = useRef(dirty);
  dirtyRef.current = dirty;

  const value = useMemo<Guard>(
    () => ({
      setDirty: (id, isDirty) =>
        setDirtyIds((prev) => {
          if (prev.has(id) === isDirty) return prev;
          const next = new Set(prev);
          if (isDirty) next.add(id);
          else next.delete(id);
          return next;
        }),
    }),
    [],
  );

  useEffect(() => {
    if (!dirty) return;
    const onUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = "";
    };
    const onClick = (e: MouseEvent) => {
      if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey) return;
      const a = (e.target as Element | null)?.closest?.("a[href]") as HTMLAnchorElement | null;
      if (!a || (a.target && a.target !== "_self") || a.hasAttribute("download")) return;
      const url = new URL(a.href, window.location.href);
      if (url.origin !== window.location.origin) return;
      if (url.pathname + url.search === window.location.pathname + window.location.search) return;
      e.preventDefault();
      e.stopPropagation();
      void askConfirm({
        title: "Leave without saving?",
        body: "You have changes that are not saved.",
        yes: "Leave",
        no: "Stay",
      }).then((leave) => {
        if (leave) navigate(url.pathname + url.search + url.hash);
      });
    };
    window.addEventListener("beforeunload", onUnload);
    document.addEventListener("click", onClick, true);
    return () => {
      window.removeEventListener("beforeunload", onUnload);
      document.removeEventListener("click", onClick, true);
    };
  }, [dirty, navigate]);

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

/** A row reports whether it has unsaved edits. Without a provider this does nothing. */
export function useReportDirty(id: string, dirty: boolean) {
  const guard = useContext(Ctx);
  useEffect(() => {
    guard?.setDirty(id, dirty);
    return () => guard?.setDirty(id, false);
  }, [guard, id, dirty]);
}
