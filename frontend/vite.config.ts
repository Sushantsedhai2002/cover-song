import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Dev: the Vite server proxies API calls to the backend on 127.0.0.1:8000.
// Production: Caddy serves dist/ and proxies /api and /internal to the backend.
export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": { target: "http://127.0.0.1:8000", changeOrigin: false },
    },
  },
  build: {
    outDir: "dist",
    sourcemap: false,
    assetsInlineLimit: 0, // no data: URLs, keeps the CSP simple
  },
});
