// Closing-date badge for a job (Phase 6). Day granularity, computed at render:
// no ticking timer.

export type ClosingBadge = { label: string; tone: "warning" | "danger" | "muted" } | null;

const DAY_MS = 24 * 60 * 60 * 1000;

export function closingBadge(
  closesAt: string | null | undefined,
  listingClosed: boolean | undefined,
  now: Date = new Date(),
): ClosingBadge {
  if (listingClosed) return { label: "Closed", tone: "danger" };
  if (!closesAt) return null;
  const closes = new Date(closesAt);
  if (Number.isNaN(closes.getTime())) return null;
  const ms = closes.getTime() - now.getTime();
  if (ms < 0) return { label: "Closed", tone: "danger" };
  const days = Math.floor(ms / DAY_MS);
  const label = days === 0 ? "Closes today" : `Closes in ${days}d`;
  return { label, tone: ms < 2 * DAY_MS ? "warning" : "muted" };
}
