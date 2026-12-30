import { defineConfig } from "@playwright/test";

/** Real-browser checks jsdom cannot do (focus, focus rings). The API is faked in the test. */
export default defineConfig({
  testDir: "e2e",
  testMatch: "*.e2e.ts", // not *.spec.ts: .gitignore has *.spec, and vitest would take it
  use: { baseURL: "http://localhost:5199" },
  webServer: [
    {
      command: "npx vite --port 5199 --strictPort",
      url: "http://localhost:5199",
      env: { VITE_API_URL: "http://api.test" },
    },
    {
      command: "npx vite --config vite.admin.config.ts --port 5198 --strictPort",
      url: "http://localhost:5198",
      env: { VITE_API_URL: "http://api.test" },
    },
  ],
});
