import type { ParsedRoute } from "@/shell/navigation";
import { ChatPage } from "./ChatPage";

export function ChatFeature({ route }: { route: ParsedRoute }) {
  const task = route.routeKind === "task" && route.routeId && /^[0-9a-f-]{36}$/i.test(route.routeId) ? route.routeId : undefined;
  return <ChatPage routeTaskId={task} />;
}
