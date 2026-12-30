// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useState } from "react";
import { StringList } from "../StringList";
import { LIMITS, newRoleProblem } from "../../../utils/limits";

afterEach(cleanup);

const seen = vi.fn();
function Roles({ start = [] as string[] }) {
  const [value, setValue] = useState(start);
  return (
    <StringList
      label="Roles"
      placeholder="role"
      split
      max={LIMITS.otherRoles}
      entryMax={LIMITS.role}
      check={async (r) => newRoleProblem(`"${r}"`, r)}
      value={value}
      onChange={(next) => {
        seen(next);
        setValue(next);
      }}
    />
  );
}
const box = () => screen.getByPlaceholderText("role") as HTMLInputElement;

describe("pasting a list of roles", () => {
  it("adds one entry per comma or line, and keeps what is refused in the box", async () => {
    render(<Roles />);
    fireEvent.paste(box(), {
      clipboardData: { getData: () => "Data Analyst\nUI/UX, 123, C#, 456" },
    });
    await waitFor(() => expect(seen).toHaveBeenLastCalledWith(["Data Analyst", "UI/UX", "C#"]));
    await waitFor(() => expect(box().value).toBe("123, 456"));
  });

  it("refuses a long entry without cutting it", async () => {
    render(<Roles />);
    const long = "x".repeat(81);
    fireEvent.change(box(), { target: { value: long } });
    fireEvent.keyDown(box(), { key: "Enter" });
    expect((await screen.findByRole("alert")).textContent).toContain("81 characters");
    expect(box().value).toBe(long);
  });
});
