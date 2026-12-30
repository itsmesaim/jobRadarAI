import { QueryClient } from "@tanstack/react-query";
import { onOtherTabChange } from "./utils/otherTabs";

export const queryClient = new QueryClient({
  defaultOptions: { queries: { retry: 1, staleTime: 30_000 } },
});

// A tab nobody is looking at only marks its data old: it loads again when it gets the focus.
onOtherTabChange(() => {
  const refetchType = document.visibilityState === "visible" ? "active" : "none";
  void queryClient.invalidateQueries({ refetchType });
});

/** Drop cached jobs/kanban when the signed-in user changes. */
export function clearUserScopedCache() {
  queryClient.removeQueries({ queryKey: ["jobs"] });
  queryClient.removeQueries({ queryKey: ["kanban"] });
  queryClient.removeQueries({ queryKey: ["crawl-status"] });
}
