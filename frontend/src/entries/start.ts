import "@/shared/styles/global.css";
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
  const { mountWorkbench } = await (workspace ??= loadWorkspace());
  mountWorkbench(root);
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
