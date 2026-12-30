import { useEffect } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { userApi } from "../api/index";
import { PREFERENCES_KEY } from "../utils/queryKeys";

/** A user with no saved timezone gets the browser's (#115). The server only fills an empty
 *  one, so this can never overwrite a choice. */
export function useBrowserTimezone() {
  const queryClient = useQueryClient();
  useEffect(() => {
    const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    if (!zone) return;
    userApi
      .defaultTimezone(zone)
      .then(() => queryClient.invalidateQueries({ queryKey: PREFERENCES_KEY }))
      .catch(() => {}); // the next visit tries again
  }, [queryClient]);
}
