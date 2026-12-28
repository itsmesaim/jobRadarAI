import { userApi } from "../../api/index";
import type { UserPreferences } from "../../types";

let queue: Promise<unknown> = Promise.resolve();

/** One save after another, so the second reads what the first wrote. A failure does not
 *  block the next. */
function inTurn(job: () => Promise<unknown>): Promise<void> {
  const run = queue.then(job).then(() => undefined);
  queue = run.catch(() => undefined);
  return run;
}

/** Save one row. Only its fields are sent and the server keeps the rest, so a save cannot
 *  undo another row, another page or a CV upload. */
export function saveRowPrefs(patch: Partial<UserPreferences>): Promise<void> {
  return inTurn(() => userApi.updatePreferences(patch));
}

/** Like saveRowPrefs, but the change is worked out from the newest server copy. Needed when a
 *  row owns one item of a list (one country card): the other items must come from the server,
 *  not from this row's older copy of the page. */
export function saveRowPrefsWith(
  build: (fresh: UserPreferences) => Partial<UserPreferences>,
): Promise<void> {
  return inTurn(async () => userApi.updatePreferences(build(await userApi.getPreferences())));
}
