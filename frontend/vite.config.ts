import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { brand } from "./vite.brand";

export default defineConfig({
  plugins: [react(), brand(__dirname, "dist")],
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "http://localhost:8000",
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ""),
      },
    },
  },
});
