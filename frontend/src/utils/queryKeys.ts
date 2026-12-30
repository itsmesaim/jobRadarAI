import type { QueryClient } from "@tanstack/react-query";
// One key per cached thing. Two spellings of the same key meant Settings saved a
// profile while the Dashboard kept showing the old copy for the 30 s stale time.
export const PREFERENCES_KEY = ["preferences"] as const;
export const CV_KEY = ["cv"] as const;

/** After the saved CV changed: everything drawn from it. The preview picture is dropped, so a
 *  deleted CV is never shown again. */
export function refreshCv(queryClient: QueryClient) {
  for (const queryKey of [CV_KEY, ["cv-templates"], ["data-summary"]])
    void queryClient.invalidateQueries({ queryKey });
  void queryClient.resetQueries({ queryKey: ["cv-preview"] });
}
