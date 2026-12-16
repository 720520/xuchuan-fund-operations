import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { fileURLToPath } from "node:url";
import { cpSync, mkdirSync } from "node:fs";
import { version as pdfVersion } from "pdfjs-dist/package.json";

// PDF fonts and CMaps stay on this server, including during local development.
function pdfAssets() {
  return {
    name: "local-pdf-assets",
    configResolved() {
      const target = new URL(`./public/pdfjs/${pdfVersion}/`, import.meta.url);
      mkdirSync(target, { recursive: true });
      for (const directory of ["cmaps", "standard_fonts"]) {
        cpSync(new URL(`./node_modules/pdfjs-dist/${directory}/`, import.meta.url), new URL(`${directory}/`, target), { recursive: true });
      }

    },
  };
}

export default defineConfig({
  plugins: [react(), pdfAssets()],
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  server: { port: 5173, strictPort: true, proxy: { "/api": "http://127.0.0.1:8000" } },
  build: { sourcemap: false, rollupOptions: { input: {
    app: fileURLToPath(new URL("./index.html", import.meta.url)),
    report: fileURLToPath(new URL("./weekly-report-preview.html", import.meta.url)),
  } } },
});
