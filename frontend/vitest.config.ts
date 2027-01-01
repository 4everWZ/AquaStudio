import path from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

const frontendDir = path.dirname(fileURLToPath(import.meta.url));

export default defineConfig({
  root: frontendDir,
  plugins: [react()],
  server: { fs: { allow: [frontendDir, path.resolve(frontendDir, "../src/tuber_studio/plugins")] } },
  resolve: {
    dedupe: ["react", "react-dom", "@testing-library/react", "vitest"],
    alias: {
      "@": path.resolve(frontendDir, "src"),
    },
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}", "../src/tuber_studio/plugins/*/frontend/**/*.test.{ts,tsx}"],
  },
});
