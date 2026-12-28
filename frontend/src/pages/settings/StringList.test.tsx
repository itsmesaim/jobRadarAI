// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { EditableRow } from "./EditableRow";
import { StringList } from "./StringList";

afterEach(cleanup);

const BOARD = "greenhouse:stripe";

function setup(
  saved: string[] = [],
  check: (entry: string) => Promise<string | null> = async () => null, // the server check
) {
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
          check={check}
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

/** A check that answers only when told to. */
function slowCheck() {
  const answers: ((bad: string | null) => void)[] = [];
  const check = () => new Promise<string | null>((resolve) => answers.push(resolve));
  return { check, answer: (i: number, bad: string | null = null) => answers[i](bad) };
}
const type = (value: string) =>
  fireEvent.change(screen.getByPlaceholderText("board"), { target: { value } });
const enter = (value: string) => {
  type(value);
  fireEvent.keyDown(screen.getByPlaceholderText("board"), { key: "Enter" });
};
const save = () => fireEvent.click(screen.getByRole("button", { name: "Save" }));

describe("nothing is lost on Save", () => {
  it("text typed but not added is saved", async () => {
    const onSave = setup([BOARD]);
    type("lever:acme");
    save();
    await waitFor(() => expect(onSave).toHaveBeenCalledWith({ ats_boards: [BOARD, "lever:acme"] }));
  });

  it("typed text the check refuses stops the save and says why", async () => {
    const onSave = setup([BOARD], async () => "No such board.");
    type("lever:nope");
    save();
    await screen.findByText("No such board.");
    expect(onSave).not.toHaveBeenCalled();
    expect((screen.getByPlaceholderText("board") as HTMLInputElement).value).toBe("lever:nope");
  });

  it("Save during a check waits for it", async () => {
    const slow = slowCheck();
    const onSave = setup([], slow.check);
    enter(BOARD);
    save();
    expect(onSave).not.toHaveBeenCalled();
    slow.answer(0);
    await waitFor(() => expect(onSave).toHaveBeenCalledWith({ ats_boards: [BOARD] }));
  });

  it("a board removed during a check stays removed", async () => {
    const slow = slowCheck();
    const onSave = setup([BOARD], slow.check);
    enter("lever:acme");
    fireEvent.click(screen.getByText(BOARD).querySelector("button")!);
    slow.answer(0);
    await screen.findByText("lever:acme");
    expect(screen.queryByText(BOARD)).toBeNull();
    save();
    await waitFor(() => expect(onSave).toHaveBeenCalledWith({ ats_boards: ["lever:acme"] }));
  });

  it("two boards added during checks are both kept", async () => {
    const slow = slowCheck();
    const onSave = setup([], slow.check);
    enter("lever:one");
    enter("lever:two");
    slow.answer(1);
    slow.answer(0);
    await screen.findByText("lever:one");
    await screen.findByText("lever:two");
    save();
    await waitFor(() => expect(onSave).toHaveBeenCalled());
    expect(onSave.mock.calls[0][0].ats_boards.sort()).toEqual(["lever:one", "lever:two"]);
  });
});
