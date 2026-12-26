// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { TimezonePicker, filterZones, localTime } from "./TimezonePicker";

afterEach(cleanup);
const ZONES = [
  "Europe/Dublin",
  "Europe/London",
  "America/New_York",
  "Asia/Kolkata",
  "Australia/Perth",
];

describe("filterZones", () => {
  it("finds by city, region or with a space for an underscore", () => {
    expect(filterZones("dub", ZONES)).toEqual(["Europe/Dublin"]);
    expect(filterZones("new york", ZONES)).toEqual(["America/New_York"]);
    expect(filterZones("asia", ZONES)).toEqual(["Asia/Kolkata"]);
  });
  it("finds a city under either name the browser may list it by", () => {
    expect(filterZones("calcutta", ZONES)).toEqual(["Asia/Kolkata"]);
    expect(filterZones("kolkata", ["Asia/Calcutta"])).toEqual(["Asia/Calcutta"]);
  });
  it("puts names that start with the text before names that only contain it", () => {
    expect(filterZones("lon", ZONES)[0]).toBe("Europe/London");
  });
  it("gives nothing for nonsense and everything for empty", () => {
    expect(filterZones("zzzz", ZONES)).toEqual([]);
    expect(filterZones("", ZONES)).toHaveLength(5);
  });
});

describe("localTime", () => {
  it("is empty for a zone the browser does not know", () => {
    expect(localTime("Not/AZone")).toBe("");
    expect(localTime("Europe/Dublin")).toMatch(/\d/);
  });
});

describe("TimezonePicker", () => {
  it("search then click picks a zone, and nothing is picked before that", () => {
    const onChange = vi.fn();
    render(<TimezonePicker value="Europe/Dublin" onChange={onChange} zones={ZONES} />);
    const box = screen.getByRole("combobox");
    expect((box as HTMLInputElement).value).toBe("Europe/Dublin");
    fireEvent.focus(box);
    fireEvent.change(box, { target: { value: "kol" } });
    expect(onChange).not.toHaveBeenCalled();
    fireEvent.mouseDown(screen.getByRole("option", { name: /Asia\/Kolkata/ }));
    expect(onChange).toHaveBeenCalledWith("Asia/Kolkata");
  });
  it("says so when nothing matches", () => {
    render(<TimezonePicker value="Europe/Dublin" onChange={() => {}} zones={ZONES} />);
    fireEvent.focus(screen.getByRole("combobox"));
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "zzz" } });
    expect(screen.getByText("No timezone matches")).toBeTruthy();
  });
});
