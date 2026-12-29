// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { EditableRow } from "./EditableRow";

afterEach(() => {
  cleanup();
  sessionStorage.clear();
});

type Src = { primary_role: string };

function setup(
  opts: { source?: Src; onSave?: (d: Src) => Promise<unknown>; empty?: boolean } = {},
) {
  const onSave = opts.onSave ?? vi.fn().mockResolvedValue(undefined);
  const source = opts.source ?? { primary_role: "Software Engineer" };
  render(
    <EditableRow
      id="role"
      label="Target role"
      summary={source.primary_role}
      emptyText={opts.empty ? "No role yet" : undefined}
      source={source}
      onSave={onSave}
    >
      {({ draft, update }) => (
        <input
          aria-label="role"
          value={draft.primary_role}
          onChange={(e) => update({ primary_role: e.target.value })}
        />
      )}
    </EditableRow>,
  );
  return { onSave: onSave as ReturnType<typeof vi.fn> };
}

const type = (value: string) =>
  fireEvent.change(screen.getByLabelText("role"), { target: { value } });

describe("EditableRow", () => {
  it("shows the saved value first, with no input until Edit is clicked", () => {
    setup();
    expect(screen.getByText("Software Engineer")).toBeTruthy();
    expect(screen.queryByLabelText("role")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    expect(screen.getByLabelText("role")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Save" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeTruthy();
  });

  it("never saves on its own: typing does not call onSave", async () => {
    vi.useFakeTimers();
    const { onSave } = setup();
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    type("Data Engineer");
    await act(async () => {
      vi.advanceTimersByTime(60_000);
    });
    expect(onSave).not.toHaveBeenCalled();
    vi.useRealTimers();
  });

  it("Save is off until something changed, then saves this row's fields once", async () => {
    const { onSave } = setup();
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    const save = screen.getByRole("button", { name: "Save" }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    type("Data Engineer");
    expect(save.disabled).toBe(false);
    fireEvent.click(save);
    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1));
    expect(onSave).toHaveBeenCalledWith({ primary_role: "Data Engineer" });
    await waitFor(() => expect(screen.queryByLabelText("role")).toBeNull()); // closed after saving
  });

  it("Cancel drops the edit: nothing is saved and reopening shows the saved value", () => {
    const { onSave } = setup();
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    type("Something else");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onSave).not.toHaveBeenCalled();
    expect(screen.getByText("Software Engineer")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    expect((screen.getByLabelText("role") as HTMLInputElement).value).toBe("Software Engineer");
  });

  it("a failed save keeps the row open, shows why, and can be retried", async () => {
    const onSave = vi
      .fn()
      .mockRejectedValueOnce({ response: { data: { detail: "Too many saves, wait a minute." } } })
      .mockResolvedValueOnce(undefined);
    setup({ onSave });
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    type("Data Engineer");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Too many saves, wait a minute.");
    expect((screen.getByLabelText("role") as HTMLInputElement).value).toBe("Data Engineer");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByLabelText("role")).toBeNull());
    expect(onSave).toHaveBeenCalledTimes(2);
  });

  it("an unanswered row says so and offers Answer", () => {
    setup({ source: { primary_role: "" }, empty: true });
    expect(screen.getByText("No role yet")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Answer" })).toBeTruthy();
  });
});

describe("an edit cut off by an expired login", () => {
  const row = (keepDraft: boolean) =>
    render(
      <EditableRow
        id="notes"
        label="Notes"
        keepDraft={keepDraft}
        summary="saved"
        source={{ text: "saved" }}
        onSave={vi.fn()}
      >
        {({ draft, update }) => (
          <input
            aria-label="notes"
            value={draft.text}
            onChange={(e) => update({ text: e.target.value })}
          />
        )}
      </EditableRow>,
    );
  const edit = (keepDraft: boolean) => {
    const view = row(keepDraft);
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    fireEvent.change(screen.getByLabelText("notes"), { target: { value: "half typed" } });
    view.unmount();
    return row(keepDraft);
  };

  it("is open again with the text, until Cancel", () => {
    const view = edit(true);
    expect((screen.getByLabelText("notes") as HTMLInputElement).value).toBe("half typed");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    view.unmount();
    row(true);
    expect(screen.queryByLabelText("notes")).toBeNull();
  });

  it("is not kept unless the row asks for it (passwords)", () => {
    edit(false);
    expect(screen.queryByLabelText("notes")).toBeNull();
    expect(sessionStorage.length).toBe(0);
  });
});
