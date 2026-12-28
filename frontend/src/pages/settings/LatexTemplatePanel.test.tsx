// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({ userApi: { getCvLatexTemplate: vi.fn() } }));
vi.mock("../../api/index", () => h);

import { LatexTemplateSection } from "./LatexTemplatePanel";

afterEach(cleanup);

describe("LatexTemplateSection", () => {
  it("says when the saved template is not used, and why", async () => {
    h.userApi.getCvLatexTemplate.mockResolvedValue({
      has_custom: true,
      name: "mine.tex",
      preview: "",
      error: "Template contains a disallowed TeX command.",
    });
    render(
      <QueryClientProvider client={new QueryClient()}>
        <LatexTemplateSection />
      </QueryClientProvider>,
    );
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Not in use");
    expect(alert.textContent).toContain("disallowed TeX command");
  });
});
