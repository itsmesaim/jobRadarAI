// Fills __APP_NAME__ and __APP_DOMAIN__ in index.html, sitemap.xml, robots.txt and manifest.webmanifest from the same
// settings as src/config.ts (VITE_APP_NAME, VITE_APP_DOMAIN in frontend/.env).
import fs from "node:fs";
import path from "node:path";
import { loadEnv, type Plugin } from "vite";

export function brand(envDir: string, outDir: string): Plugin {
  const env = loadEnv("production", envDir, "VITE_");
  const vals: Record<string, string> = {
    __APP_NAME__: env.VITE_APP_NAME || "Candour",
    __APP_DOMAIN__: env.VITE_APP_DOMAIN || "candourai.saimjs.com",
  };
  const fill = (s: string) => Object.entries(vals).reduce((t, [k, v]) => t.split(k).join(v), s);
  return {
    name: "brand",
    transformIndexHtml: fill,
    closeBundle() {
      for (const f of ["sitemap.xml", "robots.txt", "manifest.webmanifest"]) {
        const p = path.resolve(outDir, f);
        if (fs.existsSync(p)) fs.writeFileSync(p, fill(fs.readFileSync(p, "utf8")));
      }
    },
  };
}
