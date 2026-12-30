// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from "vitest";

vi.stubEnv("VITE_API_URL", "http://api.test");
let visibility = "visible";
Object.defineProperty(document, "visibilityState", { get: () => visibility });

/** Each call loads the app's modules again: one browser tab each. */
async function openTab() {
  vi.resetModules();
  const { queryClient } = await import("./queryClient");
  const { default: api } = await import("./api/client");
  return { queryClient, api };
}
const stale = (tab: Awaited<ReturnType<typeof openTab>>) =>
  tab.queryClient.getQueryState(["preferences"])?.isInvalidated;
const pause = () => new Promise((r) => setTimeout(r, 50));

beforeEach(() => {
  visibility = "visible";
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => new Response("{}", { status: url.includes("bad") ? 422 : 200 })),
  );
});
afterEach(() => vi.unstubAllGlobals());

it("a save in one tab makes the copy in another tab old at once", async () => {
  const [first, second] = [await openTab(), await openTab()];
  for (const tab of [first, second]) tab.queryClient.setQueryData(["preferences"], { a: 1 });
  await first.api.patch("/users/preferences", { a: 2 });
  await vi.waitFor(() => expect(stale(second)).toBe(true));
  expect(stale(first)).toBe(false); // the page that saved refreshes what it changed itself
});

it("reading, or a save that failed, changes nothing elsewhere", async () => {
  const [first, second] = [await openTab(), await openTab()];
  second.queryClient.setQueryData(["preferences"], { a: 1 });
  await first.api.get("/users/preferences");
  await first.api.patch("/bad", {}).catch(() => {});
  await pause();
  expect(stale(second)).toBe(false);
});

it("a tab in the background waits until it is looked at", async () => {
  const [first, second] = [await openTab(), await openTab()];
  const { QueryObserver } = await import("@tanstack/react-query");
  const queryFn = vi.fn(async () => ({ a: 1 }));
  const stop = new QueryObserver(second.queryClient, {
    queryKey: ["preferences"],
    queryFn,
  }).subscribe(() => {});
  await vi.waitFor(() => expect(queryFn).toHaveBeenCalledTimes(1));
  visibility = "hidden";
  await first.api.patch("/users/preferences", { a: 2 });
  await vi.waitFor(() => expect(stale(second)).toBe(true));
  await pause();
  expect(queryFn).toHaveBeenCalledTimes(1);
  stop();
});
