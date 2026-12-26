import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { PackReviewView } from "./PackReview";
import type { PackReviewData } from "../types";

const data: PackReviewData = {
  items: [
    {
      id: "summary-0-aa",
      where: "Summary",
      kind: "summary",
      text: "Backend engineer who builds APIs.",
      sources: [{ from: "cv", text: "Backend engineer, four years in Python." }],
      state: "pending",
    },
    {
      id: "close-0-bb",
      where: "Cover letter",
      kind: "letter",
      text: "I would like to talk.",
      sources: [{ from: "about", text: "Wants AI work." }],
      state: "removed",
    },
    {
      id: "role-0-1-cc",
      where: "Experience: Northwind Labs",
      kind: "bullet",
      text: "Set up automated testing.",
      sources: [],
      state: "accepted",
    },
  ],
  pending: 1,
  letter_words: 120,
  has_opening: false,
};

const render = (d: PackReviewData, downloading: "cv" | "cover" | null = null) =>
  renderToStaticMarkup(
    <PackReviewView
      data={d}
      busy={false}
      downloading={downloading}
      onAct={() => {}}
      onDownload={() => {}}
      onClose={() => {}}
    />,
  );

describe("PackReviewView", () => {
  it("shows each line beside its source and asks for review", () => {
    const html = render(data);
    expect(html).toContain("Backend engineer who builds APIs.");
    expect(html).toContain("Backend engineer, four years in Python.");
    expect(html).toContain("About you");
    expect(html).toContain("No source found");
    expect(html).toContain("Review these lines before you download");
    expect(html).toContain("1 left to review");
    expect(html).toContain("Download CV anyway");
    expect(html).toContain("120 words");
    expect(html).toContain("no opening");
    for (const label of ["Accept", "Edit", "Remove"]) expect(html).toContain(`>${label}<`);
  });
  it("offers plain downloads once everything is reviewed", () => {
    const html = render({ ...data, pending: 0, has_opening: true });
    expect(html).toContain(">Download CV<");
    expect(html).not.toContain("anyway");
    expect(html).not.toContain("no opening");
  });

  it("disables both download buttons and says so while a PDF is being made", () => {
    const html = render(data, "cv");
    expect(html).toContain("Preparing PDF...");
    const buttons = html.match(/<button[^>]*>[^<]*<\/button>/g) ?? [];
    const downloads = buttons.filter((b) => /Download|Preparing/.test(b));
    expect(downloads).toHaveLength(2);
    expect(downloads.every((b) => b.includes("disabled"))).toBe(true);
    expect(html.match(/Preparing PDF/g)).toHaveLength(1);
  });

  it("leaves the buttons alone when nothing is downloading", () => {
    expect(render(data)).not.toContain("Preparing PDF");
  });
});
