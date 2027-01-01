import path from "node:path";
import { fileURLToPath } from "node:url";

export const frontendDir = path.dirname(fileURLToPath(import.meta.url));

// Colocated plugin UI and shared MotionShot source run inside the frontend host.
// In particular, its Player and its frames must use the same Remotion context.
export const hostResolve = {
  alias: { "@": path.resolve(frontendDir, "src") },
  dedupe: ["react", "react-dom", "remotion"],
};
