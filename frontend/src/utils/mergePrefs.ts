/** A refetch while the form has unsaved edits: take a server value only for fields
 * the user has not touched, so a CV upload cannot wipe what they typed. */
export function mergeServerPrefs<T extends object>(local: T, before: T, next: T): T {
  const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);
  const out = { ...local };
  for (const key of Object.keys(next) as (keyof T)[]) {
    if (same(local[key], before[key])) out[key] = next[key];
  }
  return out;
}
