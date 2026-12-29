// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Overlay } from "./Modal";

afterEach(cleanup);

function Page({ inner }: { inner?: () => void }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button onClick={() => setOpen(true)}>open</button>
      {open && (
        <Overlay onEscape={() => setOpen(false)}>
          <button>first</button>
          <button>last</button>
          {inner && (
            <Overlay onEscape={inner}>
              <button>on top</button>
            </Overlay>
          )}
        </Overlay>
      )}
    </>
  );
}
const key = (k: string, shiftKey = false) =>
  fireEvent.keyDown(document.activeElement!, { key: k, shiftKey });
const open = () => {
  const opener = screen.getByText("open");
  opener.focus();
  fireEvent.click(opener);
  return opener;
};

describe("a popup and the keyboard", () => {
  it("takes focus, keeps Tab inside, closes on Escape and gives focus back", () => {
    render(<Page />);
    const opener = open();
    expect(document.activeElement).not.toBe(opener);
    key("Tab");
    expect(document.activeElement).toBe(screen.getByText("first"));
    key("Tab", true);
    expect(document.activeElement).toBe(screen.getByText("last"));
    key("Tab");
    expect(document.activeElement).toBe(screen.getByText("first"));
    key("Escape");
    expect(screen.queryByText("first")).toBeNull();
    expect(document.activeElement).toBe(opener);
  });

  it("lets only the top popup answer Escape", () => {
    const inner = vi.fn();
    render(<Page inner={inner} />);
    open();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(inner).toHaveBeenCalledOnce();
    expect(screen.getByText("first")).toBeTruthy();
  });
});
