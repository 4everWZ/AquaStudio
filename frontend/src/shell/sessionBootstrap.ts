import { apiGet } from "@/shared/api/client";
import type { SystemSettings, SystemStatus } from "@/shared/hooks/useAppSession";
import { readDisplay } from "@/shared/api/display";

export const readSettings = () => apiGet<"/api/v1/system/settings", SystemSettings>("/api/v1/system/settings");
export const readStatus = () => apiGet<"/api/v1/system/status", SystemStatus>("/api/v1/system/status");

export function beginSession() {
  // The login hint never grants access. Each request checks its own session.
  return Promise.all([
    readSettings(),
    readStatus(),
    readDisplay()
      .then(value => ({ value }), (error: unknown) => ({ error })),
  ]);
}

export type SessionBootstrap = ReturnType<typeof beginSession>;
