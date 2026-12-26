// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { Link, MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const ask = vi.hoisted(() => vi.fn());
vi.mock("../../components/askConfirm", () => ({ askConfirm: ask }));

import { EditableRow } from "./EditableRow";
import { LeaveGuardProvider } from "./LeaveGuard";

beforeEach(() => ask.mockReset());
afterEach(cleanup);

function page() {
  render(
    <MemoryRouter initialEntries={["/settings"]}>
      <LeaveGuardProvider>
        <Routes>
          <Route
            path="/settings"
            element={
              <>
                <Link to="/jobs">Jobs</Link>
                <EditableRow
                  id="role"
                  label="Target role"
                  summary="Engineer"
                  source={{ role: "Engineer" }}
                  onSave={async () => {}}
                >
                  {({ draft, update }) => (
                    <input
                      aria-label="role"
                      value={draft.role}
                      onChange={(e) => update({ role: e.target.value })}
                    />
                  )}
                </EditableRow>
              </>
            }
          />
          <Route path="/jobs" element={<p>Jobs page</p>} />
        </Routes>
      </LeaveGuardProvider>
    </MemoryRouter>,
  );
}

const edit = (value?: string) => {
  fireEvent.click(screen.getByRole("button", { name: "Edit" }));
  if (value) fireEvent.change(screen.getByLabelText("role"), { target: { value } });
};

/** True when the page asks the browser to confirm before closing or reloading. */
const unloadBlocked = () => {
  const e = new Event("beforeunload", { cancelable: true });
  window.dispatchEvent(e);
  return e.defaultPrevented;
};

describe("leave guard", () => {
  it("does not warn when nothing is being edited", () => {
    page();
    expect(unloadBlocked()).toBe(false);
    fireEvent.click(screen.getByText("Jobs"));
    expect(ask).not.toHaveBeenCalled();
  });

  it("does not warn for a row that is open but unchanged", async () => {
    page();
    edit();
    expect(unloadBlocked()).toBe(false);
  });

  it("warns on close or reload while a row has unsaved edits", () => {
    page();
    edit("Data Engineer");
    expect(unloadBlocked()).toBe(true);
  });

  it("stops warning once the row is cancelled", () => {
    page();
    edit("Data Engineer");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(unloadBlocked()).toBe(false);
  });

  it("asks before an in-app link, and Stay keeps the page and the edit", async () => {
    ask.mockResolvedValue(false);
    page();
    edit("Data Engineer");
    fireEvent.click(screen.getByText("Jobs"));
    await waitFor(() => expect(ask).toHaveBeenCalledTimes(1));
    await act(async () => {});
    expect(screen.queryByText("Jobs page")).toBeNull();
    expect((screen.getByLabelText("role") as HTMLInputElement).value).toBe("Data Engineer");
  });

  it("Leave goes on to the link", async () => {
    ask.mockResolvedValue(true);
    page();
    edit("Data Engineer");
    fireEvent.click(screen.getByText("Jobs"));
    expect(await screen.findByText("Jobs page")).toBeTruthy();
  });
});
