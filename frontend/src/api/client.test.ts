// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.stubEnv("VITE_API_URL", "http://api.test");

/** A server that never answers: fetch only ends when the caller gives up. */
const silent = vi.fn(
  (_url: string, init?: RequestInit) =>
    new Promise<Response>((_, reject) => {
      init?.signal?.addEventListener("abort", () =>
        reject(new DOMException("aborted", "AbortError")),
      );
    }),
);

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal("fetch", silent);
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("a request that gets no answer", () => {
  it.each([
    ["get", 30_000],
    ["post", 180_000],
  ] as const)("%s gives up and says so", async (method, ms) => {
    const { default: api, getErrorDetail } = await import("./client");
    let error: unknown;
    void api[method]("/jobs").catch((e) => (error = e));
    await vi.advanceTimersByTimeAsync(ms - 1);
    expect(error).toBeUndefined();
    await vi.advanceTimersByTimeAsync(1);
    expect(getErrorDetail(error)).toBe("This is taking too long. Try again.");
    expect((error as Error).message).toBe("This is taking too long. Try again.");
  });

  it("covers downloads and the pack stream too", async () => {
    const { jobsApi } = await import("./index");
    const errors: string[] = [];
    void jobsApi.downloadApplyPackCv("j1").catch((e) => errors.push(e.message));
    void jobsApi.streamApplyPack("j1", () => {}).catch((e) => errors.push(e.message));
    await vi.advanceTimersByTimeAsync(300_000);
    expect(errors).toEqual(Array(2).fill("This is taking too long. Try again."));
  });
});

describe("saving settings", () => {
  it("gives up long before other work does (G11)", async () => {
    const { userApi, SAVE_TIMEOUT } = await import("./index");
    expect(SAVE_TIMEOUT).toBeLessThanOrEqual(30_000);
    const call = userApi.updatePreferences({ nationality: "Irish" }).catch((e) => e);
    await vi.advanceTimersByTimeAsync(SAVE_TIMEOUT);
    expect((await call).response.data.detail).toBe("This is taking too long. Try again.");
  });
});
