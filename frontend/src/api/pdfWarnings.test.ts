// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";

vi.stubEnv("VITE_API_URL", "http://api.test");
afterEach(() => vi.unstubAllGlobals());

const download = async (headers: Record<string, string>) => {
  URL.createObjectURL = () => "blob:x";
  URL.revokeObjectURL = () => {};
  HTMLAnchorElement.prototype.click = () => {};
  vi.stubGlobal("fetch", async () => new Response("%PDF", { headers }));
  const { jobsApi } = await import("./index");
  return jobsApi.downloadApplyPackCv("j1");
};

it("a CV download lists the lines that were left out", async () => {
  const lines = ["Built café APIs, 100% tested", "Ran the on-call rota"];
  const { leftOut, warnings } = await download({
    "X-Apply-Pack-Left-Out": encodeURIComponent(JSON.stringify(lines)),
  });
  expect(leftOut).toEqual(lines);
  expect(warnings).toEqual([]);
});

it("a CV that does not fit says that no line was removed", async () => {
  const { leftOut, warnings } = await download({
    "X-Apply-Pack-Warnings": "page_overflow",
    "X-Apply-Pack-Overflow": "true",
  });
  expect(leftOut).toEqual([]);
  expect(warnings).toEqual(["Your CV is longer than one page. No lines were left out."]);
});
