import { realpathSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { searchForWorkspaceRoot } from "vite";
import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

export default defineConfig({
  // Resolve Windows build junctions before Rollup derives relative HTML asset names.
  root: realpathSync.native(fileURLToPath(new URL(".", import.meta.url))),
  plugins: [react()],
  server: {
    fs: {
      allow: [searchForWorkspaceRoot("."), "../../examples/plugins"],
    },
    watch: {
      ignored: ["**/src-tauri/target/**", "**/src-tauri/gen/**"],
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: "./src/test/setup.ts",
    css: true,
    include: ["src/**/*.{test,spec}.{js,mjs,cjs,ts,mts,cts,jsx,tsx}"],
    exclude: ["tests/e2e/**", "node_modules/**", "dist/**"],
  },
});
