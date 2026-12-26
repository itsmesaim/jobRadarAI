// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { CountryPicker } from "./CountryPicker";

afterEach(cleanup);

const setup = (taken: string[] = []) => {
  const onChange = vi.fn();
  const onAddMany = vi.fn();
  render(<CountryPicker taken={taken} value="" onChange={onChange} onAddMany={onAddMany} />);
  const options = () =>
    [...screen.getByLabelText("Country to add").querySelectorAll("option")].map((o) => o.value);
  return { onChange, onAddMany, options };
};

describe("CountryPicker", () => {
  it("finds Saudi Arabia by typing part of the name", () => {
    const { options } = setup();
    fireEvent.change(screen.getByLabelText("Search countries"), { target: { value: "saud" } });
    expect(options()).toEqual(["", "Saudi Arabia"]);
  });

  it("GCC narrows to the six Gulf countries and adds them all", () => {
    const { options, onAddMany } = setup();
    fireEvent.click(screen.getByRole("button", { name: "GCC" }));
    expect(options()).toHaveLength(7);
    fireEvent.click(screen.getByRole("button", { name: "Add all 6 GCC countries" }));
    expect(onAddMany).toHaveBeenCalledWith([
      "Bahrain", "Kuwait", "Oman", "Qatar", "Saudi Arabia", "United Arab Emirates",
    ]); // prettier-ignore
  });

  it("Europe and Americas narrow the list, but are too big to add in one go", () => {
    const { options } = setup();
    fireEvent.click(screen.getByRole("button", { name: "Europe" }));
    expect(options()).toContain("Ireland");
    expect(options()).not.toContain("Canada");
    expect(screen.queryByRole("button", { name: /Add all/ })).toBeNull();
    expect(screen.getByText(/room for 8/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Americas" }));
    expect(options()).toContain("Canada");
  });

  it("hides countries already added and says when nothing matches", () => {
    const { options } = setup(["Saudi Arabia"]);
    fireEvent.change(screen.getByLabelText("Search countries"), { target: { value: "saudi" } });
    expect(options()).toEqual([""]);
    expect(screen.getByText("No match")).toBeTruthy();
  });
});
