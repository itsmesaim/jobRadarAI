/** The server counts AI use in tokens; people see credits (1 credit = 1,000 tokens). */
export const creditsOf = (tokens: number) => Math.floor(Math.max(0, tokens) / 1000);

export const fmtCredits = (tokens: number) =>
  `${creditsOf(tokens).toLocaleString()} credit${creditsOf(tokens) === 1 ? "" : "s"}`;

/** Query options for the credits and limits snapshot (`["crawl-status"]`). Zero stale time and
 * "always" mean the numbers are re-read on page load and every time the window regains focus,
 * so a top-up or midnight reset on the server shows up without a manual reload. */
export const CREDITS_KEY = ["crawl-status"] as const;
export const CREDITS_REFETCH = {
  staleTime: 0,
  refetchOnMount: "always",
  refetchOnWindowFocus: "always",
} as const;

/** Call after anything that spends or refunds credits. */
export const refreshCredits = (qc: {
  invalidateQueries: (o: { queryKey: readonly unknown[] }) => unknown;
}) => qc.invalidateQueries({ queryKey: CREDITS_KEY });

export interface CreditsStatus {
  daily_token_limit?: number;
  daily_tokens_used?: number;
  monthly_token_limit?: number;
  monthly_tokens_used?: number;
  daily_tokens_remaining?: number | null;
  monthly_tokens_remaining?: number | null;
  token_quota_unlimited?: boolean;
  topup_credits_remaining?: number;
  promo_credits_remaining?: number;
}

/** One place that decides "out of credits", so the banner, the Score button and the chat page agree.
 * Recharged credits count: a user with an empty daily allowance but a top-up is NOT blocked. */
export function creditGate(usage: CreditsStatus | undefined, isFull = false) {
  const dailyLimit = usage?.daily_token_limit ?? 0;
  const monthlyLimit = usage?.monthly_token_limit ?? 0;
  const unlimited =
    isFull || !!usage?.token_quota_unlimited || (dailyLimit <= 0 && monthlyLimit <= 0);
  // Credits from an offer count the same way: they are spent before the daily ones.
  const hasTopup =
    (usage?.topup_credits_remaining ?? 0) + (usage?.promo_credits_remaining ?? 0) > 0;
  const dailyLeft =
    dailyLimit > 0 ? Math.max(0, dailyLimit - (usage?.daily_tokens_used ?? 0)) : null;
  const monthlyLeft =
    monthlyLimit > 0 ? Math.max(0, monthlyLimit - (usage?.monthly_tokens_used ?? 0)) : null;
  const dailyOut = !unlimited && !hasTopup && dailyLimit > 0 && dailyLeft === 0;
  const monthlyOut = !unlimited && !hasTopup && monthlyLimit > 0 && monthlyLeft === 0;
  const blocked = dailyOut || monthlyOut;
  const nearLimit =
    !unlimited && !hasTopup && dailyLimit > 0 && (blocked || (dailyLeft ?? 0) <= dailyLimit * 0.2);
  return { unlimited, hasTopup, dailyLeft, monthlyLeft, dailyOut, monthlyOut, blocked, nearLimit };
}

/** Button text for scoring the jobs the after-search run left alone. */
export function scoreRestLabel(count: number, credits: number | null | undefined): string {
  if (count <= 0) return "Score jobs";
  return credits && credits > 0
    ? `Score the rest (${credits.toLocaleString()} credits)`
    : `Score the rest (${count})`;
}
