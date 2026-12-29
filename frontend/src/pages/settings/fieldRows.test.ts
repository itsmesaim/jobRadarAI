// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import typesSource from "../../types/index.ts?raw";
import { PENDING_FIELDS, PORTED_FIELDS } from "./fieldRows";

/** Every key of the UserPreferences interface, read from the source so a new field cannot slip by. */
function preferenceFields(): string[] {
  const body = typesSource.split("export interface UserPreferences {")[1].split("\n}\n")[0];
  const keys: string[] = [];
  let depth = 0;
  for (const line of body.split("\n")) {
    const m = depth === 0 && line.match(/^  ([a-z_]+)\??:/);
    if (m) keys.push(m[1]);
    depth += (line.match(/\{/g) ?? []).length - (line.match(/\}/g) ?? []).length;
  }
  return keys;
}

describe("every UserPreferences field has a row", () => {
  const all = preferenceFields();
  const ported = Object.values(PORTED_FIELDS).flatMap((f) => [...(f ?? [])]);

  it("reads the interface", () => {
    expect(all.length).toBeGreaterThan(30);
    expect(all).toContain("timezone");
    expect(all).not.toContain("summary"); // nested cv_sections keys are not fields
  });

  it("each field is on a ported section or on the pending list, never both, never twice", () => {
    expect(new Set(ported).size).toBe(ported.length);
    expect(new Set(PENDING_FIELDS).size).toBe(PENDING_FIELDS.length);
    for (const f of ported) expect(PENDING_FIELDS).not.toContain(f);
    const missing = all.filter(
      (f) => !ported.includes(f as never) && !PENDING_FIELDS.includes(f as never),
    );
    expect(missing).toEqual([]);
  });

  it("names no field that does not exist", () => {
    const stale = [...ported, ...PENDING_FIELDS].filter((f) => !all.includes(f));
    expect(stale).toEqual([]);
  });
});
