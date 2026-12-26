import { execSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { describe, expect, it } from "vitest";
import { brand } from "../vite.brand";

const front = path.resolve(__dirname, "..");
const pub = (f: string) => path.join(front, "public", f);
const manifest = JSON.parse(fs.readFileSync(pub("manifest.webmanifest"), "utf8"));

/** Width and height from a PNG's header. */
const pngSize = (file: string) => {
  const b = fs.readFileSync(file);
  expect(b.subarray(1, 4).toString()).toBe("PNG");
  return [b.readUInt32BE(16), b.readUInt32BE(20)];
};

describe("web app manifest", () => {
  it("is installable: name, start page, standalone, theme", () => {
    expect(manifest.start_url).toBe("/");
    expect(manifest.display).toBe("standalone");
    expect(manifest.theme_color).toMatch(/^#[0-9a-f]{6}$/i);
    expect(manifest.name).toBe("__APP_NAME__"); // filled from VITE_APP_NAME at build
  });

  it("has 192 and 512 icons and a maskable one, and the files are those sizes", () => {
    const by = (size: string, purpose: string) =>
      manifest.icons.find(
        (i: { sizes: string; purpose: string }) => i.sizes === size && i.purpose === purpose,
      );
    for (const [size, purpose] of [
      ["192x192", "any"],
      ["512x512", "any"],
      ["512x512", "maskable"],
    ]) {
      const icon = by(size, purpose);
      expect(icon, `${size} ${purpose}`).toBeTruthy();
      const [w, h] = size.split("x").map(Number);
      expect(pngSize(pub(icon.src))).toEqual([w, h]);
    }
  });

  it("has an apple touch icon PNG and index.html links everything", () => {
    expect(pngSize(pub("apple-touch-icon.png"))).toEqual([180, 180]);
    const html = fs.readFileSync(path.join(front, "index.html"), "utf8");
    expect(html).toContain('rel="manifest" href="/manifest.webmanifest"');
    expect(html).toContain('rel="apple-touch-icon" href="/apple-touch-icon.png"');
    expect(html).toContain('name="theme-color"');
  });

  it("the brand step puts the real name in the built manifest", () => {
    const out = fs.mkdtempSync(path.join(os.tmpdir(), "brand-"));
    fs.copyFileSync(pub("manifest.webmanifest"), path.join(out, "manifest.webmanifest"));
    const plugin = brand(front, out) as { closeBundle: () => void };
    plugin.closeBundle();
    const built = JSON.parse(fs.readFileSync(path.join(out, "manifest.webmanifest"), "utf8"));
    expect(built.name).not.toContain("__APP_");
    expect(built.name.length).toBeGreaterThan(0);
    expect(built.short_name).toBe(built.name);
  });
});

describe("no caching service worker", () => {
  it("none is registered, so a deploy is never served stale", () => {
    const hits = execSync(`grep -rln "serviceWorker\\|workbox" src index.html public || true`, {
      cwd: front,
    })
      .toString()
      .split("\n")
      .filter((f) => f && !f.endsWith("InstallApp.tsx") && !f.endsWith("InstallApp.test.tsx"));
    expect(hits).toEqual([]);
    expect(
      fs
        .readdirSync(path.join(front, "public"))
        .filter((f) => /^(sw|service-worker|workbox)/i.test(f)),
    ).toEqual([]);
  });
});
