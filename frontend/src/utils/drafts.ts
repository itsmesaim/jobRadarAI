import { useAuthStore } from "../hooks/useStores";

// Unsent text, kept in this tab so an expired login does not lose it.
const PREFIX = "draft:";
const userId = (): string | undefined => useAuthStore.getState().user?.id;

export function loadDraft<T>(name: string): T | null {
  const raw = sessionStorage.getItem(PREFIX + name);
  return raw ? (JSON.parse(raw) as { value: T }).value : null;
}

/** null removes it. */
export function saveDraft(name: string, value: unknown) {
  if (value === null) return sessionStorage.removeItem(PREFIX + name);
  sessionStorage.setItem(PREFIX + name, JSON.stringify({ user: userId(), value }));
}

/** Sign out drops everything; signing in drops what another account typed. */
export function dropDrafts(keepUserId?: string) {
  for (const key of Object.keys(sessionStorage)) {
    if (!key.startsWith(PREFIX)) continue;
    const owner = JSON.parse(sessionStorage.getItem(key)!).user;
    if (!keepUserId || (owner && owner !== keepUserId)) sessionStorage.removeItem(key);
  }
}
