/** Limits on what a user types. Mirrors backend/services/settings_limits.py, which enforces
 *  them. Nothing is cut here: a value over a limit is shown as a problem. A value already
 *  saved is never a problem, so an old long one blocks nothing. */
export const LIMITS = {
  role: 80,
  otherRoles: 10,
  skill: 60,
  skills: 30,
  industry: 80,
  industries: 20,
  board: 300,
  boards: 40,
  nationality: 60,
  switching: 100,
  link: 300,
  nameMin: 2,
  name: 80,
  cvLocation: 100,
  city: 60,
  visa: 120,
  notes: 5000,
  overrideSkill: 60,
  overrideContext: 500,
  chat: 4000,
} as const;

/** Commas and new lines separate pasted entries. */
export const splitList = (text: string): string[] =>
  text
    .split(/[,\n\r]+/)
    .map((part) => part.trim())
    .filter(Boolean);

export const tooLong = (name: string, value: string, max: number): string | null =>
  value.length > max ? `${name} is ${value.length} characters. The limit is ${max}.` : null;

/** The first changed field of a row that is over its limit. */
export function longField<T extends object>(
  draft: T,
  saved: T,
  fields: Partial<Record<keyof T, readonly [name: string, max: number]>>,
): string | null {
  for (const [key, rule] of Object.entries(fields) as [keyof T, readonly [string, number]][]) {
    const value = String(draft[key] ?? "");
    if (value === String(saved[key] ?? "")) continue;
    const problem = tooLong(rule[0], value, rule[1]);
    if (problem) return problem;
  }
  return null;
}

const LINK =
  /https?:\/\/|ftp:\/\/|\bwww\.|\b[\w-]+\.(?:com|org|ie|co\.uk|co\.in)\b|\b[\w-]+\.(?:io|co|uk|in|ae|ai|dev|app|ly|me)\//i;

/** Why this is not a job title, or null. C++, C#, .NET, UI/UX, R&D and Arabic pass. */
export function roleProblem(role: string): string | null {
  if (/[\p{Cc}\p{Cs}\p{Co}\u202A-\u202E\u2066-\u2069]/u.test(role))
    return "has hidden or control characters";
  if (/[\p{So}\uFE0F\u20E3]/u.test(role)) return "cannot have emojis or symbols";
  if (LINK.test(role)) return "cannot be a web address";
  return /\p{L}/u.test(role) ? null : "needs at least one letter";
}

type Contact = { name: string; cv_location: string };

/** Why a changed name or location cannot be printed on a CV, or null. */
export function contactProblem(draft: Contact, saved: Contact): string | null {
  const [name, place] = [draft.name.trim(), draft.cv_location.trim()];
  if (name !== saved.name) {
    if (name.length < LIMITS.nameMin) return `Name needs at least ${LIMITS.nameMin} characters.`;
    const why = roleProblem(name);
    const long = tooLong("Name", name, LIMITS.name);
    if (long || why) return long ?? `Name ${why}.`;
  }
  if (!place || place === saved.cv_location) return null;
  const why = roleProblem(place);
  return tooLong("Location", place, LIMITS.cvLocation) ?? (why && `Location ${why}.`);
}

export function newRoleProblem(name: string, role: string): string | null {
  const long = tooLong(name, role, LIMITS.role);
  if (long) return long;
  const why = role.trim() ? roleProblem(role) : null;
  return why ? `${name} ${why}.` : null;
}
