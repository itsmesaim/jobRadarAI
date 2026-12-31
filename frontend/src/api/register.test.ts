import { afterEach, expect, it, vi } from "vitest";

const post = vi.hoisted(() => vi.fn(async () => ({ data: {} })));
vi.mock("./client", async (real) => ({ ...(await real<object>()), default: { post } }));

import { authApi } from "./index";

afterEach(() => vi.clearAllMocks());

it("tells the server the browser's time zone at sign-up", async () => {
  await authApi.register("New", "new@example.com", "long-enough-1");
  expect(post).toHaveBeenCalledWith(
    "/auth/register",
    expect.objectContaining({ timezone: Intl.DateTimeFormat().resolvedOptions().timeZone }),
  );
});
