// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";

vi.mock("./NotificationBell", () => ({ NotificationBell: () => null }));
vi.mock("./CvHistoryBell", () => ({ CvHistoryBell: () => null }));
import { loadDraft, saveDraft } from "../utils/drafts";
import { Navbar } from "./Navbar";

afterEach(cleanup);

it("calls the Settings page Settings, in both menus", () => {
  render(
    <MemoryRouter>
      <Navbar />
    </MemoryRouter>,
  );
  const links = screen.getAllByRole("link", { name: "Settings" });
  expect(links.map((a) => a.getAttribute("href"))).toEqual(["/settings", "/settings"]);
  expect(screen.queryByText("Profile")).toBeNull();
});

it("drops unsent text on Sign out", () => {
  saveDraft("chat:j1", "half a question");
  render(
    <MemoryRouter>
      <Navbar />
    </MemoryRouter>,
  );
  fireEvent.click(screen.getByTitle("Sign out"));
  expect(loadDraft("chat:j1")).toBeNull();
});
