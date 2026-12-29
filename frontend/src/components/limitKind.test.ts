import { describe, expect, it } from "vitest";
import { limitKindFor } from "./LimitContactModal";

describe("limitKindFor", () => {
  it.each([
    [
      "You have used all your AI credits today. They reset at midnight (50 credits).",
      "token_daily",
    ],
    ["You have used all your AI credits this month (900 credits). Contact us.", "token_monthly"],
    ["A tailored CV and cover letter needs about 9 credits and you have 0 left.", "token_daily"],
    ["Free search limit reached (3/day). Contact us for more access.", "search"],
    ["Daily job chat limit reached (20 AI replies/day). It resets tomorrow.", "chat"],
    ["CV upload limit reached (3/day). Try again tomorrow.", "cv_upload"],
    ["Apply pack is a premium feature. Contact us for full access.", "apply_pack"],
  ])("opens the right window for %s", (detail, kind) => {
    expect(limitKindFor(429, detail)).toBe(kind);
  });

  it("opens none when waiting is the answer, or for other errors", () => {
    expect(limitKindFor(429, "Too many requests. Please wait and try again.")).toBeNull();
    expect(limitKindFor(429, "Your remaining credits are in use by another request.")).toBeNull();
    expect(limitKindFor(500, "Search limit reached")).toBeNull();
  });
});
