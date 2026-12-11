import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { GapsPrep } from "./GapsPrep";

describe("GapsPrep", () => {
  it("shows the private notes and says they are not in the letter", () => {
    const html = renderToStaticMarkup(
      <GapsPrep ats={{ gaps_and_prep: ["Gap: Kubernetes. Prep: run kind locally."] }} />,
    );
    expect(html).toContain("Gaps and prep");
    expect(html).toContain("Kubernetes");
    expect(html).toContain("not in your cover letter");
  });
  it("renders nothing without gaps", () => {
    expect(renderToStaticMarkup(<GapsPrep ats={{ gaps_and_prep: [" ", ""] }} />)).toBe("");
    expect(renderToStaticMarkup(<GapsPrep ats={{}} />)).toBe("");
  });
});
