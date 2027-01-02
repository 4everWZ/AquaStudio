import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
// Subscribe before lazy workspaces can report issues, including a failed initial load.
import "@/features/operations/IssueLogStore";
import { prepareWorkbenchRoute, renderWorkbench, renderWorkbenchRoute } from "@/app/routes";
import { ActiveReplayGuard } from "@/features/live/ReplayCapture";
import { AppShell } from "@/shell/AppShell";
import { parseHashRoute } from "@/shell/navigation";

export function mountWorkbench(rootEl: HTMLElement) {
  prepareWorkbenchRoute(parseHashRoute(window.location.hash));
  createRoot(rootEl).render(
    <StrictMode>
      <ActiveReplayGuard />
      <AppShell renderRoute={renderWorkbenchRoute} renderWorkspace={renderWorkbench} />
    </StrictMode>
  );
}
