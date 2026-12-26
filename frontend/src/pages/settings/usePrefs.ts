import { useCallback } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import toast from "react-hot-toast";
import { userApi } from "../../api/index";
import { fromServer } from "../../utils/defaultPrefs";
import { PREFERENCES_KEY } from "../../utils/queryKeys";
import type { UserPreferences } from "../../types";
import { saveRowPrefs, saveRowPrefsWith } from "./savePrefs";

/** The saved preferences, and a row saver: it writes only that row's fields, refreshes the
 *  page data and says "Saved". A failure throws, so the row stays open and shows why. */
export function usePrefs() {
  const queryClient = useQueryClient();
  const { data, isLoading } = useQuery({
    queryKey: PREFERENCES_KEY,
    queryFn: userApi.getPreferences,
  });
  const saveRow = useCallback(
    async (patch: Partial<UserPreferences>) => {
      await saveRowPrefs(patch);
      await queryClient.invalidateQueries({ queryKey: PREFERENCES_KEY });
      toast.success("Saved");
    },
    [queryClient],
  );
  const saveRowWith = useCallback(
    async (build: (fresh: UserPreferences) => Partial<UserPreferences>) => {
      await saveRowPrefsWith(build);
      await queryClient.invalidateQueries({ queryKey: PREFERENCES_KEY });
      toast.success("Saved");
    },
    [queryClient],
  );
  return { prefs: data ? fromServer(data) : undefined, isLoading, saveRow, saveRowWith };
}
