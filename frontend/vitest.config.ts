import path from "node:path";
import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";
import { frontendDir, hostResolve } from "./vite.host";

export default defineConfig({
  root: frontendDir,
  plugins: [react()],
  server: {
    fs: {
      allow: [
        frontendDir,
        path.resolve(frontendDir, "../src/tuber_studio/plugins"),
        path.resolve(frontendDir, "../remotion-studio/src"),
      ],
    },
  },
  resolve: {
    ...hostResolve,
    dedupe: [...hostResolve.dedupe, "@testing-library/react", "vitest"],
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}", "../src/tuber_studio/plugins/*/frontend/**/*.test.{ts,tsx}"],
  },
});
