import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The loader is a `file:..` dependency whose real files live in the parent folder
// (and import a .wasm via import.meta.url). Allow fs access to the parent and keep the
// loader out of esbuild pre-bundling so the wasm URL resolves correctly.
export default defineConfig({
  plugins: [react()],
  server: { fs: { allow: [".."] } },
  optimizeDeps: { exclude: ["geoparquet-lod-loader"] },
  assetsInclude: ["**/*.wasm", "**/*.geoparquet"],
});
