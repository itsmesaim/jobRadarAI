import { describe, expect, it } from "vitest";
import { downloadMessage } from "./downloadMessage";

const err = (status: number, detail?: string) =>
  Object.assign(new Error(detail ?? "x"), { response: { status, data: { detail } } });

describe("downloadMessage", () => {
  it("shows the server's own reason", () => {
    expect(
      downloadMessage(
        "Cover letter",
        err(500, "Could not compile the cover letter PDF. Try again."),
      ),
    ).toBe("Could not compile the cover letter PDF. Try again.");
  });
  it("says to build the pack only when it is missing", () => {
    expect(downloadMessage("CV", err(404, "Not found"))).toBe("Build the apply pack first");
    expect(downloadMessage("CV", err(409, "Pack out of date"))).toBe("Build the apply pack first");
  });
  it("does not blame the pack for other failures", () => {
    expect(downloadMessage("Cover letter", new Error("x"))).toBe(
      "Cover letter download failed. Try again.",
    );
    expect(downloadMessage("CV", err(503, "Busy, try again in a moment."))).toBe(
      "Busy, try again in a moment.",
    );
  });
});
