import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
// Subscribe before lazy workspaces can report issues, including a failed initial load.
import "@/features/operations/IssueLogStore";
import { prepareWorkbenchRoute, renderWorkbench, renderWorkbenchRoute } from "@/app/routes";
import { ActiveReplayGuard } from "@/features/live/ReplayCapture";
import type { SessionBootstrap } from "@/shell/sessionBootstrap";
import { AppShell } from "@/shell/AppShell";
import { parseHashRoute } from "@/shell/navigation";

export function mountWorkbench(rootEl: HTMLElement, initialSession: SessionBootstrap) {
  prepareWorkbenchRoute(parseHashRoute(window.location.hash));
  createRoot(rootEl).render(
    <StrictMode>
      <ActiveReplayGuard />
      <AppShell initialSession={initialSession} renderRoute={renderWorkbenchRoute} renderWorkspace={renderWorkbench} />
    </StrictMode>
  );
}
