// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SettingsShell } from "./SettingsShell";
import { SETTINGS_SECTIONS } from "./sections";

afterEach(cleanup);

const shell = (props: Partial<React.ComponentProps<typeof SettingsShell>> = {}) => {
  const onSelect = vi.fn();
  const view = render(
    <SettingsShell section={null} onSelect={onSelect} {...props}>
      <p>section content</p>
    </SettingsShell>,
  );
  return { onSelect, ...view };
};

describe("SettingsShell", () => {
  it("lists the seven sections in the menu and in the phone list", () => {
    shell();
    const nav = within(screen.getByRole("navigation", { name: "Settings sections" }));
    expect(nav.getAllByRole("button")).toHaveLength(7);
    for (const s of SETTINGS_SECTIONS) expect(screen.getAllByText(s.label).length).toBe(2);
  });

  it("picking a section reports its id", () => {
    const { onSelect } = shell();
    const nav = within(screen.getByRole("navigation", { name: "Settings sections" }));
    fireEvent.click(nav.getByRole("button", { name: "Account" }));
    expect(onSelect).toHaveBeenCalledWith("account");
  });

  it("marks the open section, and the first one when none is chosen", () => {
    shell({ section: "ai" });
    const nav = within(screen.getByRole("navigation", { name: "Settings sections" }));
    expect(nav.getByRole("button", { name: "AI and credits" }).getAttribute("aria-current")).toBe(
      "page",
    );
    cleanup();
    shell();
    const nav2 = within(screen.getByRole("navigation", { name: "Settings sections" }));
    expect(nav2.getByRole("button", { name: "Profile" }).getAttribute("aria-current")).toBe("page");
  });

  it("an open section shows a back link that returns to the list", () => {
    const { onSelect, container } = shell({ section: "profile" });
    expect(container.querySelector(".s2-page")?.className).toContain("has-section");
    fireEvent.click(screen.getByRole("button", { name: /Settings$/ }));
    expect(onSelect).toHaveBeenCalledWith(null);
  });

  it("no section means the phone list is showing", () => {
    const { container } = shell();
    expect(container.querySelector(".s2-page")?.className).toContain("no-section");
  });

  it("shows a small Ready chip, or how many items are left and opens setup", () => {
    shell({ missing: 0 });
    expect(screen.getByText("Ready")).toBeTruthy();
    cleanup();
    const onFinishSetup = vi.fn();
    shell({ missing: 2, onFinishSetup });
    fireEvent.click(screen.getByRole("button", { name: "2 left" }));
    expect(onFinishSetup).toHaveBeenCalledTimes(1);
    expect(screen.queryByText("Ready")).toBeNull();
  });

  it("uses a section's own summary line in the phone list when given", () => {
    shell({ summaries: { ai: "312 credits left today" } });
    expect(screen.getByText("312 credits left today")).toBeTruthy();
  });
});
