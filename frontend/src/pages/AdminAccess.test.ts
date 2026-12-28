// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import { buildAccessPayload, buildFormFromUser } from "./Admin";

const user = (over = {}) =>
  ({
    search_limit: 3,
    rating_limit: 10,
    daily_token_limit: 100_000,
    monthly_token_limit: 1_000_000,
    admin_notes: "",
    ...over,
  }) as unknown as Parameters<typeof buildFormFromUser>[0];

const PAST = "2026-01-01T00:00:00+00:00";
const future = () => new Date(Date.now() + 3_600_000).toISOString();

describe("saving user access", () => {
  it.each([
    ["no grant", {}],
    ["an ended grant", { full_access_until: PAST }],
    ["a live grant", { full_access_until: future() }],
    ["permanent access", { full_access: true }],
  ])("sends only the note for a user with %s", (_, over) => {
    const before = buildFormFromUser(user(over));
    const after = { ...before, notes: "called them" };
    expect(buildAccessPayload(after, before)).toEqual({ notes: "called them" });
  });

  it("does not show an ended grant as temporary access", () => {
    expect(buildFormFromUser(user({ full_access_until: PAST })).access_level).toBe("limited");
  });

  it("sends a grant the admin picked", () => {
    const before = buildFormFromUser(user({ full_access_until: PAST }));
    expect(buildAccessPayload({ ...before, access_level: "temp_12h" }, before)).toEqual({
      full_access_duration_hours: 12,
    });
  });

  it("sends only the limit the admin changed, and never turns empty into 0", () => {
    const before = buildFormFromUser(user());
    expect(buildAccessPayload({ ...before, daily_token_limit: 5000 }, before)).toEqual({
      daily_token_limit: 5000,
    });
    expect(buildAccessPayload({ ...before, daily_token_limit: "" }, before)).toEqual({});
  });
});
