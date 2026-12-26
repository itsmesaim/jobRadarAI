import { QueryClient } from "@tanstack/react-query";
import { describe, expect, it } from "vitest";
import { PREFERENCES_KEY } from "./queryKeys";

import dashboard from "../pages/Dashboard.tsx?raw";
import chat from "../pages/JobChatPage.tsx?raw";
import settings from "../pages/Settings.tsx?raw";

const PAGES = [
  ["Settings", settings],
  ["Dashboard", dashboard],
  ["JobChatPage", chat],
] as const;

describe("one cache key for the user's preferences", () => {
  it.each(PAGES)("%s uses PREFERENCES_KEY, not a literal", (_name, src) => {
    expect(src).not.toMatch(/queryKey:\s*\["prefs"\]/);
    expect(src).not.toMatch(/queryKey:\s*\["preferences"\]/);
  });

  it("invalidating it marks the cached query stale", async () => {
    const qc = new QueryClient();
    qc.setQueryData(PREFERENCES_KEY, { primary_role: "old" });
    await qc.invalidateQueries({ queryKey: PREFERENCES_KEY });
    expect(qc.getQueryState(PREFERENCES_KEY)?.isInvalidated).toBe(true);
  });
});
