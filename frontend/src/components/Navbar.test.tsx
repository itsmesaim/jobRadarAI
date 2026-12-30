// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";

vi.mock("./NotificationBell", () => ({ NotificationBell: () => null }));
vi.mock("./CvHistoryBell", () => ({ CvHistoryBell: () => null }));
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
