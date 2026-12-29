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

describe("the API client", () => {
  const call = async (status: number, body: object, path = "/jobs") => {
    const location = { pathname: "/login", search: "", hash: "", href: "" };
    const fetch = vi.fn(async () => new Response(JSON.stringify(body), { status }));
    vi.stubGlobal("location", location);
    vi.stubGlobal("fetch", fetch);
    const { default: api, getErrorDetail } = await import("./client");
    const error = await api.post(path, {}).then(
      () => undefined,
      (e) => e,
    );
    return { fetch, location, detail: getErrorDetail(error), status: error?.response?.status };
  };

  it("sends the saved token", async () => {
    localStorage.setItem("token", "tok-1");
    const { fetch } = await call(200, {});
    expect(fetch).toHaveBeenCalledWith(
      "http://api.test/jobs",
      expect.objectContaining({
        headers: expect.objectContaining({ Authorization: "Bearer tok-1" }),
      }),
    );
  });

  it("passes on the server's words for a 500", async () => {
    const got = await call(500, { detail: "The search service is down." });
    expect([got.status, got.detail]).toEqual([500, "The search service is down."]);
  });

  it("leaves a wrong password on the page instead of going to login", async () => {
    const got = await call(401, { detail: "Invalid email or password." }, "/auth/login");
    expect([got.location.href, got.detail]).toEqual(["", "Invalid email or password."]);
  });
});
