// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { InstallApp, isIos } from "./InstallApp";

const IPHONE =
  "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Safari/604.1";
const standalone = (on: boolean) =>
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    value: () => ({ matches: on, addEventListener() {}, removeEventListener() {} }),
  });

function offer() {
  const e = new Event("beforeinstallprompt", { cancelable: true }) as Event & {
    prompt: ReturnType<typeof vi.fn>;
    userChoice: Promise<unknown>;
  };
  e.prompt = vi.fn().mockResolvedValue(undefined);
  e.userChoice = Promise.resolve({ outcome: "accepted" });
  act(() => void window.dispatchEvent(e));
  return e;
}

beforeEach(() => standalone(false));
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("Install app button", () => {
  it("is hidden until the browser offers install", () => {
    render(<InstallApp />);
    expect(screen.queryByRole("button", { name: /Install app/ })).toBeNull();
    offer();
    expect(screen.getByRole("button", { name: /Install app/ })).toBeTruthy();
  });

  it("asks the browser to install when clicked, then goes away", async () => {
    render(<InstallApp />);
    const e = offer();
    expect(e.defaultPrevented).toBe(true); // no browser mini bar on top of ours
    await act(
      async () => void fireEvent.click(screen.getByRole("button", { name: /Install app/ })),
    );
    expect(e.prompt).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("button", { name: /Install app/ })).toBeNull();
  });

  it("goes away once the app is installed", () => {
    render(<InstallApp />);
    offer();
    act(() => void window.dispatchEvent(new Event("appinstalled")));
    expect(screen.queryByRole("button", { name: /Install app/ })).toBeNull();
  });

  it("never shows inside the installed app", () => {
    standalone(true);
    render(<InstallApp />);
    offer();
    expect(screen.queryByRole("button", { name: /Install app/ })).toBeNull();
  });

  it("on iPhone shows an Add to Home Screen hint instead of a prompt", () => {
    vi.spyOn(window.navigator, "userAgent", "get").mockReturnValue(IPHONE);
    render(<InstallApp />);
    expect(screen.queryByText(/Add to Home Screen/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Install app/ }));
    expect(screen.getByRole("status").textContent).toMatch(/Add to Home Screen/);
  });

  it("detects iPhone, iPad (also as a Mac with touch) and not a desktop", () => {
    expect(isIos(IPHONE, 5)).toBe(true);
    expect(isIos("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit Safari", 5)).toBe(
      true,
    );
    expect(isIos("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit Safari", 0)).toBe(
      false,
    );
    expect(isIos("Mozilla/5.0 (X11; Linux x86_64) Chrome/120", 0)).toBe(false);
  });
});
