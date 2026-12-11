import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import path from "node:path";
import { brand } from "./vite.brand";

// Separate admin app: own entry, own bundle (dist-admin), own domain in production.
// Shares src/ (api client, stores, Admin page) with the user app.
export default defineConfig({
  root: "admin",
  publicDir: "../public",
  envDir: "..", // root is admin/, but VITE_API_URL lives in frontend/.env
  plugins: [react(), brand(__dirname, "dist-admin")],
  // root is admin/, but the code lives in ../src: let "/src/..." point there.
  resolve: { alias: [{ find: /^\/src\//, replacement: path.resolve(__dirname, "src") + "/" }] },
  define: { "import.meta.env.VITE_ADMIN_APP": JSON.stringify("1") },
  build: { outDir: "../dist-admin", emptyOutDir: true },
  server: {
    port: 5175,
    fs: { allow: [".."] },
    proxy: {
      "/api": {
        target: "http://localhost:8000",
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ""),
      },
    },
  },
});
