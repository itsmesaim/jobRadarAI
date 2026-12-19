import { describe, expect, it } from "vitest";
import type { AiModelCatalogEntry } from "../types";
import { groupModels, patchFor, stateOf } from "./modelRows";

const entry = (over: Partial<AiModelCatalogEntry>): AiModelCatalogEntry => ({
  id: "1",
  provider: "openai",
  model: "m",
  label: "M",
  purpose: "rating",
  active: true,
  is_default: false,
  ...over,
});

describe("model rows", () => {
  it("shows one row per model with every use", () => {
    const rows = groupModels([
      entry({}),
      entry({ id: "2", purpose: "job_chat", is_default: true }),
      entry({ id: "3", provider: "mistral" }),
    ]);
    expect(rows).toHaveLength(2);
    const openai = rows.find((r) => r.provider === "openai")!;
    expect(stateOf(openai.uses.rating)).toBe("on");
    expect(stateOf(openai.uses.job_chat)).toBe("default");
    expect(stateOf(openai.uses.cv_parsing)).toBe("none");
  });
  it("clears default and backup when set back to enabled", () => {
    expect(patchFor("on")).toEqual({ active: true, is_default: false, is_backup: false });
    expect(patchFor("off")).toEqual({ active: false });
  });
});
