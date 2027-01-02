import "@/shared/styles/global.css";
import { beginSession } from "@/shell/sessionBootstrap";
import { mountLogin } from "@/shell/loginForm";

const root = document.getElementById("root")!;
const guest = document.documentElement.hasAttribute("data-studio-login");

// Start the selected chat chunk alongside the shell, without mounting consumers
// or opening any streams until the session is available.
function loadWorkspace() {
  if (!location.hash || location.hash === "#chat") void import("@/features/chat").catch(() => {});
  return import("./workbench");
}

let workspace: ReturnType<typeof loadWorkspace> | undefined;
async function openWorkspace() {
  const initialSession = beginSession();
  // Attach a rejection handler immediately, even while the shell is downloading.
  // AppShell consumes this same promise and presents any authentication error.
  void initialSession.catch(() => {});
  const { mountWorkbench } = await (workspace ??= loadWorkspace());
  mountWorkbench(root, initialSession);
}

if (guest) {
  mountLogin(root, openWorkspace);
  workspace = loadWorkspace();
  void workspace.catch(() => { workspace = undefined; });
} else {
  void openWorkspace().catch(() => {
    root.textContent = "工作台加载失败，请刷新页面重试。";
  });
}
