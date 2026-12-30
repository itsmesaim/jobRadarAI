// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import { matchesUser, type UserFilter } from "../pages/Admin";
import { guessProvider } from "../utils/modelRows";
import { groupProblems } from "./AiIssues";
import { logRows } from "./LogsPage";

describe("AI issues", () => {
  it("counts one problem once, whatever name the job has or id the error has", () => {
    const fail = (over: object) => ({
      kind: "ai_failure", operation: "chat", model: "m", detail: "Timeout after 30", email: "a@x.com",
      at: "2026-12-30", ...over,
    }); // prettier-ignore
    const [first, second, ...rest] = groupProblems([
      fail({}),
      fail({
        operation: "job_chat",
        detail: "Timeout after 45",
        email: "b@x.com",
        provider: "xai",
      }),
      fail({ operation: "rating" }),
      { kind: "chat_escalated", operation: "chat" },
    ]);
    expect(first).toMatchObject({ job: "Job chat", count: 2, provider: "xai" });
    expect(first.people.size).toBe(2);
    expect(second.job).toBe("Job rating");
    expect(rest).toEqual([]);
  });
});

describe("logs", () => {
  it("puts every kind in one list, newest first", () => {
    const rows = logRows({
      audit: [{ at: "2026-12-28T10:00:00", action: "user_plan", detail: "a@x.com: Plus" }],
      mail: [{ at: "2026-12-30T10:00:00", subject: "Hi", recipients: 1 }],
      failed_crawls: [
        {
          at: "2026-12-29T10:00:00",
          email: "a@x.com",
          errors: [{ source: "jsearch", kind: "quota" }],
        },
      ],
      source_alerts: [{ day: "2026-12-27", source: "jsearch", kind: "auth" }],
    });
    expect(rows.map((r) => r.kind)).toEqual(["mail", "search", "admin", "source"]);
    expect(rows[1].what).toBe("JSearch out of quota");
    expect(rows[2].what).toBe("user plan: a@x.com: Plus");
  });
});

describe("user filters", () => {
  const now = Date.parse("2026-12-30T12:00:00Z");
  const all: UserFilter = { term: "", show: "all", seen: "any", usage: "any" };
  const user = (over = {}) =>
    ({
      name: "Lea", email: "lea@x.com", searches_used: 0, search_limit: 3,
      daily_token_limit: 100_000, daily_tokens_used: 0, last_active_at: "2026-12-30T09:00:00Z", ...over,
    }) as unknown as Parameters<typeof matchesUser>[0]; // prettier-ignore
  const has = (f: Partial<UserFilter>, over = {}) => matchesUser(user(over), { ...all, ...f }, now);

  it("searches notes too", () => {
    expect(has({ term: "bank" }, { admin_notes: "Pays by bank" })).toBe(true);
    expect(has({ term: "bank" })).toBe(false);
  });
  it("splits by access", () => {
    expect(has({ show: "limited" })).toBe(true);
    expect(has({ show: "plan" }, { plan_id: "p" })).toBe(true);
    expect(has({ show: "limited" }, { plan_id: "p" })).toBe(false);
    expect(has({ show: "asked" }, { rating_model_request: { model: "m", note: "" } })).toBe(true);
    expect(has({ show: "asked" })).toBe(false);
  });
  it("finds quiet users and those at a limit", () => {
    expect(has({ seen: "quiet" })).toBe(false);
    expect(has({ seen: "quiet" }, { last_active_at: undefined })).toBe(true);
    expect(has({ usage: "limit" })).toBe(false);
    expect(has({ usage: "limit" }, { searches_used: 3 })).toBe(true);
    expect(has({ usage: "limit" }, { searches_used: 3, full_access: true })).toBe(false);
  });
});

it("guesses the provider from what a user typed", () => {
  expect(["claude-opus", "GPT-5", "grok-4", "mystery"].map(guessProvider)).toEqual([
    "anthropic", "openai", "xai", "",
  ]); // prettier-ignore
});
