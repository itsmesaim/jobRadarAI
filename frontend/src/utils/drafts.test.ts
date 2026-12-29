// @vitest-environment jsdom
import { afterEach, describe, expect, it } from "vitest";
import { useAuthStore } from "../hooks/useStores";
import { dropDrafts, loadDraft, saveDraft } from "./drafts";

afterEach(() => sessionStorage.clear());
const as = (id: string) => useAuthStore.setState({ user: { id } });

describe("unsent text", () => {
  it("comes back for the same account and is gone for another", () => {
    as("u1");
    saveDraft("chat:j1", "half a question");
    dropDrafts("u1");
    expect(loadDraft("chat:j1")).toBe("half a question");
    dropDrafts("u2");
    expect(loadDraft("chat:j1")).toBeNull();
  });

  it("is removed when there is nothing to keep, and on sign out", () => {
    saveDraft("a", "x");
    saveDraft("a", null);
    expect(loadDraft("a")).toBeNull();
    saveDraft("b", "y");
    dropDrafts();
    expect(loadDraft("b")).toBeNull();
  });
});
