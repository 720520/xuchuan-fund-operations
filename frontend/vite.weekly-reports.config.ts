import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { cpSync } from "node:fs";
import { fileURLToPath } from "node:url";

// Separate build: never replaces the operating platform's dist or serves its API.
export default defineConfig({
  root: fileURLToPath(new URL(".", import.meta.url)),
  publicDir: false,
  plugins: [react(), { name: 'report-web-fonts', closeBundle() {
    cpSync(new URL('./public/report-fonts/', import.meta.url), new URL('../runtime/weekly-report-preview-web/report-fonts/', import.meta.url), { recursive: true });
  } }],
  build: {
    outDir: fileURLToPath(new URL("../runtime/weekly-report-preview-web", import.meta.url)),
    emptyOutDir: true,
    rollupOptions: { input: fileURLToPath(new URL("weekly-report-preview.html", import.meta.url)) },
  },
});
