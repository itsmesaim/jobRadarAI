// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { EditableRow } from "./EditableRow";
import { StringList } from "./StringList";

afterEach(cleanup);

const BOARD = "greenhouse:stripe";

function setup(saved: string[] = []) {
  const onSave = vi.fn().mockResolvedValue(undefined);
  render(
    <EditableRow
      id="boards"
      label="Company career pages"
      summary={saved.join(", ")}
      source={{ ats_boards: saved }}
      onSave={onSave}
    >
      {({ draft, update }) => (
        <StringList
          label="Company career pages"
          value={draft.ats_boards}
          onChange={(ats_boards) => update({ ats_boards })}
          placeholder="board"
          check={async () => null} // the server check: async, says it is fine
        />
      )}
    </EditableRow>,
  );
  fireEvent.click(screen.getByRole("button", { name: "Edit" }));
  return onSave;
}

describe("a list inside a settings row", () => {
  it("adding an entry keeps the row open and Save sends it", async () => {
    const onSave = setup();
    const box = screen.getByPlaceholderText("board");
    fireEvent.change(box, { target: { value: BOARD } });
    fireEvent.click(box.nextElementSibling as HTMLElement); // the + button
    await waitFor(() => expect(screen.getByText(BOARD)).toBeTruthy());
    expect(onSave).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(onSave).toHaveBeenCalledWith({ ats_boards: [BOARD] }));
  });

  it("Enter adds the entry without saving the row", () => {
    const onSave = setup([BOARD]);
    const box = screen.getByPlaceholderText("board");
    fireEvent.change(box, { target: { value: "lever:acme" } });
    // false = preventDefault was called, so the browser will not submit the form
    expect(fireEvent.keyDown(box, { key: "Enter" })).toBe(false);
    expect(onSave).not.toHaveBeenCalled();
  });

  it("removing an entry does not save by itself", () => {
    const onSave = setup([BOARD]);
    fireEvent.click(screen.getByText(BOARD).querySelector("button")!);
    expect(onSave).not.toHaveBeenCalled();
  });
});
