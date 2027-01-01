import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { needsReview, PackReviewView } from "./PackReview";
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

describe("a line only the user's note says", () => {
  const noted: PackReviewData = {
    ...data,
    unconfirmed: 1,
    items: [
      {
        ...data.items[0],
        sources: [{ from: "note", text: "Say I have 5 years of Rust" }],
        confirm: true,
      },
    ],
  };

  it("names the note as the source and asks to confirm the claim", () => {
    const html = render(noted);
    expect(html).toContain("Your note");
    expect(html).not.toContain("undefined");
    expect(html).toContain("This comes from your note, not your CV.");
    expect(html).toContain(">Confirm<");
  });

  it("does not offer Accept all when only lines to confirm are left", () => {
    expect(render(noted)).not.toContain("Accept all");
    expect(render({ ...noted, pending: 2 })).toContain("Accept all");
  });

  it("opens the review again until it is confirmed", () => {
    expect(needsReview({ pending: 1, unconfirmed: 1, seen: true })).toBe(true);
    expect(needsReview({ pending: 1, unconfirmed: 0, seen: true })).toBe(false);
  });
});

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

describe("when the review opens", () => {
  it("opens on the first download only", () => {
    expect(needsReview({ pending: 2, seen: false })).toBe(true);
    expect(needsReview({ pending: 2 })).toBe(true);
    expect(needsReview({ pending: 2, seen: true })).toBe(false); // downloaded from it before
    expect(needsReview({ pending: 0, seen: false })).toBe(false); // nothing left to review
    expect(needsReview(null)).toBe(false); // the check failed: the download reports it
  });
});

describe("while a PDF is being made", () => {
  it("greys the download buttons and says it takes a moment", () => {
    const html = render(data, "cv");
    expect(html).toContain("Preparing your PDF, this can take a moment.");
    const downloads = (html.match(/<button[^>]*>[^<]*<\/button>/g) ?? []).filter((b) =>
      /Download|Preparing/.test(b),
    );
    expect(downloads).toHaveLength(2);
    expect(downloads.every((b) => b.includes("is-preparing"))).toBe(true);
  });
  it("shows nothing extra when idle", () => {
    const html = render(data);
    expect(html).not.toContain("Preparing your PDF");
    expect(html).not.toContain("is-preparing");
  });
});
