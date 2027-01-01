// @vitest-environment jsdom
import { render } from "@testing-library/react";
import { expect, it } from "vitest";
import { JobText } from "./JobText";

const shape = (text: string) =>
  [...render(<JobText text={text} />).container.querySelectorAll("h3, p, li")].map(
    (el) => `${el.tagName} ${el.textContent}`,
  );

it("reads headings, lists and paragraphs", () => {
  expect(shape("Requirements:\n\u2022 Python\n\n\u2022 SQL\nApply by Friday.")).toEqual([
    "H3 Requirements",
    "LI Python",
    "LI SQL",
    "P Apply by Friday.",
  ]);
});

it("keeps every word of a post with no structure", () => {
  const text = "We build pipelines.\nYou will own them, end to end\nSalary 50,000";
  expect(
    shape(text)
      .join(" ")
      .replace(/\b(P|H3|LI) /g, ""),
  ).toBe(text.replace(/\n/g, " "));
});

it("does not take a closing line for a heading", () => {
  expect(shape("Join us.\n\nAcme Ltd")).toEqual(["P Join us.", "P Acme Ltd"]);
});
