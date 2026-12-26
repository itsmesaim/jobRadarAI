import { userApi } from "../../api/index";
import type { UserPreferences } from "../../types";

/** Save one row. The server replaces every preference it is sent, so the row's fields go on
 *  top of the newest server copy, never on a page-wide draft: an open row cannot save
 *  another row's unsaved edit, and a change made elsewhere (a CV upload) is not lost. */
export async function saveRowPrefs(patch: Partial<UserPreferences>): Promise<void> {
  const fresh = await userApi.getPreferences();
  await userApi.updatePreferences({ ...fresh, ...patch });
}

/** Like saveRowPrefs, but the change is worked out from the newest server copy. Needed when a
 *  row owns one item of a list (one country card): the other items must come from the server,
 *  not from this row's older copy of the page. */
export async function saveRowPrefsWith(
  build: (fresh: UserPreferences) => Partial<UserPreferences>,
): Promise<void> {
  const fresh = await userApi.getPreferences();
  await userApi.updatePreferences({ ...fresh, ...build(fresh) });
}
