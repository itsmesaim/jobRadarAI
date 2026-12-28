import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({ getPreferences: vi.fn(), updatePreferences: vi.fn() }));
vi.mock("../../api/index", () => ({ userApi: api }));

import { saveRowPrefs, saveRowPrefsWith } from "./savePrefs";

beforeEach(() => vi.resetAllMocks());

describe("saveRowPrefs", () => {
  it("sends only this row's fields, so it cannot undo another save", async () => {
    api.updatePreferences.mockResolvedValue({});
    await saveRowPrefs({ key_skills: ["Python", "React"] });
    expect(api.updatePreferences).toHaveBeenCalledWith({ key_skills: ["Python", "React"] });
    expect(api.getPreferences).not.toHaveBeenCalled();
  });

  it("two changes to one list at the same moment both survive", async () => {
    let saved = ["Ireland"];
    api.getPreferences.mockImplementation(async () => ({ avoid_industries: [...saved] }));
    api.updatePreferences.mockImplementation(async (p) => {
      saved = p.avoid_industries;
    });
    const add = (name: string) =>
      saveRowPrefsWith((fresh) => ({ avoid_industries: [...fresh.avoid_industries, name] }));
    await Promise.all([add("Germany"), add("France")]);
    expect(saved).toEqual(["Ireland", "Germany", "France"]);
  });

  it("a failed save does not block the next one", async () => {
    api.updatePreferences.mockRejectedValueOnce(new Error("offline")).mockResolvedValue({});
    await expect(saveRowPrefs({ primary_role: "X" })).rejects.toThrow("offline");
    await saveRowPrefs({ primary_role: "Y" });
    expect(api.updatePreferences).toHaveBeenLastCalledWith({ primary_role: "Y" });
  });

  it("does not save a list change when the server copy cannot be read", async () => {
    api.getPreferences.mockRejectedValue(new Error("offline"));
    await expect(saveRowPrefsWith(() => ({ primary_role: "X" }))).rejects.toThrow("offline");
    expect(api.updatePreferences).not.toHaveBeenCalled();
  });
});
