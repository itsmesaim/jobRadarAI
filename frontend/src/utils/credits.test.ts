import { QueryClient } from "@tanstack/react-query";
import { describe, expect, it } from "vitest";
import {
  CREDITS_KEY,
  CREDITS_REFETCH,
  creditGate,
  refreshCredits,
  scoreRestLabel,
} from "./credits";

const emptyDaily = {
  daily_token_limit: 100_000,
  daily_tokens_used: 100_000,
  monthly_token_limit: 1_000_000,
  monthly_tokens_used: 100_000,
};

describe("creditGate", () => {
  it("blocks a user whose daily allowance is used up and who has no top-up", () => {
    const g = creditGate(emptyDaily);
    expect(g.blocked).toBe(true);
    expect(g.dailyOut).toBe(true);
    expect(g.nearLimit).toBe(true);
  });

  it("does NOT block after a top-up: the E2E bug (banner said used up, Score sent nothing)", () => {
    const g = creditGate({ ...emptyDaily, topup_credits_remaining: 500 });
    expect(g.hasTopup).toBe(true);
    expect(g.blocked).toBe(false);
    expect(g.nearLimit).toBe(false);
  });

  it("a status without the top-up field behaves as no top-up", () => {
    expect(creditGate(emptyDaily).hasTopup).toBe(false);
  });

  it("blocks on the monthly allowance too", () => {
    const g = creditGate({ ...emptyDaily, daily_tokens_used: 0, monthly_tokens_used: 1_000_000 });
    expect(g.monthlyOut).toBe(true);
    expect(g.blocked).toBe(true);
  });

  it("warns near the limit but does not block", () => {
    const g = creditGate({ ...emptyDaily, daily_tokens_used: 90_000 });
    expect(g.nearLimit).toBe(true);
    expect(g.blocked).toBe(false);
  });

  it("never blocks full access or unlimited quota", () => {
    expect(creditGate(emptyDaily, true).blocked).toBe(false);
    expect(creditGate({ ...emptyDaily, token_quota_unlimited: true }).blocked).toBe(false);
    expect(creditGate({}).blocked).toBe(false);
  });
});

describe("credits refetching", () => {
  it("is always stale and re-reads on page load and on window focus", () => {
    expect(CREDITS_REFETCH.staleTime).toBe(0);
    expect(CREDITS_REFETCH.refetchOnMount).toBe("always");
    expect(CREDITS_REFETCH.refetchOnWindowFocus).toBe("always");
  });

  it("refreshCredits marks the credits query stale so it refetches after a spend", async () => {
    const qc = new QueryClient();
    qc.setQueryData(CREDITS_KEY, { daily_tokens_used: 1 });
    expect(qc.getQueryState(CREDITS_KEY)?.isInvalidated).toBe(false);
    await refreshCredits(qc);
    expect(qc.getQueryState(CREDITS_KEY)?.isInvalidated).toBe(true);
  });
});

describe("scoreRestLabel", () => {
  it("shows the estimated cost", () => {
    expect(scoreRestLabel(12, 42)).toBe("Score the rest (42 credits)");
  });
  it("falls back to the job count when no estimate exists", () => {
    expect(scoreRestLabel(12, null)).toBe("Score the rest (12)");
  });
  it("is plain when nothing is waiting", () => {
    expect(scoreRestLabel(0, 0)).toBe("Score jobs");
  });
});
