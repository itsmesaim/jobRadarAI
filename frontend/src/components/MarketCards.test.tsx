import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { MarketCards } from "./MarketCards";
import { addMarket, marketsError, parseCities, parseSalary } from "../utils/markets";
import { mergeServerPrefs } from "../utils/mergePrefs";

const india = addMarket([], "India");

describe("country cards", () => {
  it("adds a country with salary and sponsorship not answered, and asks for both", () => {
    expect(india[0]).toMatchObject({ country: "India", sponsorship: "", salary_amount: null });
    const html = renderToStaticMarkup(<MarketCards markets={india} onChange={() => {}} />);
    expect(html).toContain("Expected salary here");
    expect(html).toContain("Can you work there?");
    expect(html).toContain("Salary not set");
  });
  it("keeps the values of a switched off card", () => {
    const html = renderToStaticMarkup(
      <MarketCards
        markets={[{ ...india[0], active: false, salary_amount: 3000000 }]}
        onChange={() => {}}
      />,
    );
    expect(html).toContain("Switched off");
    expect(html).toContain('value="3000000"');
  });
  it("sends null for an empty salary and limits cities", () => {
    expect(parseSalary("")).toBeNull();
    expect(parseSalary("0")).toBeNull();
    expect(parseSalary("60000")).toBe(60000);
    // A sixth city is kept and reported, never dropped without a word (G5).
    const six = parseCities("a, b, a,, c,d,e,f");
    expect(six).toEqual(["a", "b", "c", "d", "e", "f"]);
    expect(marketsError([{ ...india[0], cities: six }])).toContain("up to 5 cities");
  });
  it("cannot add a ninth card or the same country twice", () => {
    let cards = india;
    for (const c of "ABCDEFGHIJ") cards = addMarket(cards, c);
    expect(cards).toHaveLength(8);
    expect(addMarket(india, "India")).toHaveLength(1);
  });
  it("says which card is missing its currency", () => {
    expect(marketsError(india)).toBeNull();
    expect(marketsError([{ ...india[0], salary_amount: 5 }])).toContain("India");
  });
});

describe("refetch with unsaved edits", () => {
  it("takes new server values only for untouched fields", () => {
    const before = { role: "Dev", summary: "old" };
    const local = { role: "AI Engineer", summary: "old" };
    const next = { role: "Dev", summary: "new" };
    expect(mergeServerPrefs(local, before, next)).toEqual({
      role: "AI Engineer",
      summary: "new",
    });
  });
});
