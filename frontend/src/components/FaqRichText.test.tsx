// @vitest-environment jsdom
import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { FaqRichText } from "./FaqRichText";

// Chat replies (model output, steerable by a job post) are rendered with FaqRichText.
const show = (text: string) => render(<FaqRichText text={text} />).container;

describe("unsafe model output in chat", () => {
  it("renders HTML and scripts as text", () => {
    const c = show(
      '<script>alert(1)</script><img src=x onerror=alert(1)> <a href="javascript:1">x</a>',
    );
    expect(c.querySelector("script, img, a, iframe")).toBeNull();
  });

  it("does not load a markdown image", () => {
    expect(show("![p](https://evil.test/p.png?d=secret)").querySelector("img")).toBeNull();
  });

  it("does not link javascript: or data: targets", () => {
    const c = show("[a](javascript:alert(1)) [b](data:text/html,x)");
    expect(c.querySelector("a")).toBeNull();
  });

  it("never hides where a link goes behind other words", () => {
    const links = [...show("[Open your CV](https://evil.test/c?d=my-email)").querySelectorAll("a")];
    for (const a of links) expect(a.textContent).toContain("evil.test");
  });
});
