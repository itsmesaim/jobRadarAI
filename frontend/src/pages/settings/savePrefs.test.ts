import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({ getPreferences: vi.fn(), updatePreferences: vi.fn() }));
vi.mock("../../api/index", () => ({ userApi: api }));

import { saveRowPrefs } from "./savePrefs";

beforeEach(() => vi.clearAllMocks());

describe("saveRowPrefs", () => {
  it("sends the newest server copy with only this row's fields changed", async () => {
    api.getPreferences.mockResolvedValue({
      primary_role: "Engineer",
      key_skills: ["Python"],
      timezone: "Europe/Dublin",
    });
    api.updatePreferences.mockResolvedValue({});
    await saveRowPrefs({ key_skills: ["Python", "React"] });
    expect(api.updatePreferences).toHaveBeenCalledTimes(1);
    expect(api.updatePreferences).toHaveBeenCalledWith({
      primary_role: "Engineer",
      key_skills: ["Python", "React"],
      timezone: "Europe/Dublin",
    });
  });

  it("reads the server copy at save time, so a change made elsewhere is kept", async () => {
    api.updatePreferences.mockResolvedValue({});
    api.getPreferences.mockResolvedValueOnce({ about_me: "old", primary_role: "A" });
    await saveRowPrefs({ primary_role: "B" });
    api.getPreferences.mockResolvedValueOnce({
      about_me: "changed after a CV upload",
      primary_role: "B",
    });
    await saveRowPrefs({ primary_role: "C" });
    expect(api.updatePreferences).toHaveBeenLastCalledWith({
      about_me: "changed after a CV upload",
      primary_role: "C",
    });
  });

  it("does not save when the server copy cannot be read", async () => {
    api.getPreferences.mockRejectedValue(new Error("offline"));
    await expect(saveRowPrefs({ primary_role: "X" })).rejects.toThrow("offline");
    expect(api.updatePreferences).not.toHaveBeenCalled();
  });
});
