import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// Dev: Vite serves the UI and proxies /api to the Flask process (port 5050 by
// default, or JOBHUB_PORT). Prod: `npm run build` emits dist/, which Flask
// serves by itself with this dev server off.
const apiTarget = `http://127.0.0.1:${process.env.JOBHUB_PORT ?? "5050"}`;

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    proxy: {
      "/api": { target: apiTarget, changeOrigin: true },
    },
  },
  build: {
    outDir: "dist",
    // Localhost tool — source maps add weight for no benefit in prod serving.
    sourcemap: false,
  },
});
