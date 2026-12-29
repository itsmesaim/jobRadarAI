// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";

vi.stubEnv("VITE_API_URL", "http://api.test");
afterEach(() => {
  vi.resetModules();
  vi.unstubAllGlobals();
  localStorage.clear();
});

const expired = async () => {
  const location = { pathname: "/jobs/j1", search: "", hash: "", href: "" };
  vi.stubGlobal("location", location);
  vi.stubGlobal("fetch", async () => new Response("{}", { status: 401 }));
  const { default: api } = await import("./client");
  await api.get("/jobs").catch(() => {});
  return location.href;
};

describe("a 401", () => {
  it("tells the login page the session ended", async () => {
    localStorage.setItem("token", "old");
    expect(await expired()).toBe("/login?next=%2Fjobs%2Fj1&reason=expired");
  });

  it("keeps saying it when a later request, sent without a token, also gets a 401", async () => {
    localStorage.setItem("token", "old");
    await expired();
    expect(await expired()).toContain("reason=expired");
  });

  it("says nothing of a session to someone who had none", async () => {
    expect(await expired()).toBe("/login?next=%2Fjobs%2Fj1");
  });
});
