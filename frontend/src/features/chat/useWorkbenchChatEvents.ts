import { useEffect, useLayoutEffect, useRef } from "react";
import { ApiError } from "@/shared/api/client";
import { subscribeAgentChatEvents, subscribeControlEvents } from "@/shared/api/sse";
import { dispatchControlSync } from "@/shared/ui/SessionOverrideBanner";
import { dispatchAutomationSync } from "./types";
import type { ChatEventListener } from "./CompanionContext";

/** The authenticated workbench owns the existing push stream even off the Chat route. */
type Stream = "delivery" | "control";

export function useWorkbenchChatEvents(onUnauthorized: () => void, onEvent: ChatEventListener, scope: string) {
  const callbacks = useRef({ onUnauthorized, onEvent });
  const established = useRef(new Set<Stream>());
  useLayoutEffect(() => {
    callbacks.current = { onUnauthorized, onEvent };
  }, [onUnauthorized, onEvent]);

  useEffect(() => {
    const reconnects = new Map<Stream, ReturnType<typeof setTimeout>>();
    const controllers = new Map<Stream, AbortController>();
    let disposed = false;
    let legacyControlStream = false;
    function controlUpdated(data: unknown) {
      const payload = data && typeof data === "object" ? data as Record<string, unknown> : {};
      dispatchControlSync({
        domains: Array.isArray(payload.domains)
          ? payload.domains.filter((value): value is string => typeof value === "string")
          : undefined,
        scope: typeof payload.scope === "string" ? payload.scope : undefined,
        batch_id: typeof payload.batch_id === "string" ? payload.batch_id : undefined,
        action: typeof payload.action === "string" ? payload.action : undefined,
        active_overrides: payload.active_overrides && typeof payload.active_overrides === "object"
          ? payload.active_overrides as Record<string, unknown>
          : undefined,
        refresh: true,
      });
      dispatchAutomationSync({ refresh: true });
    }
    async function connect(stream: Stream) {
      if (disposed) return;
      const controller = new AbortController();
      controllers.set(stream, controller);
      try {
        const subscribe = stream === "control" ? subscribeControlEvents : subscribeAgentChatEvents;
        await subscribe({
          signal: controller.signal,
          onUnauthorized: () => { if (!disposed) callbacks.current.onUnauthorized(); },
          onEvent(event, data) {
            if (disposed) return;
            if (event === "ready") {
              // Initial data is owned by the mounted views. A reconnect can have
              // missed events, so reconcile that stream once after a real gap.
              if (!established.current.has(stream)) {
                established.current.add(stream);
                return;
              }
              if (stream === "control" || legacyControlStream) controlUpdated(null);
              if (stream === "control") return;
            }
            if (event === "control_updated") {
              // Older servers provide updates on the delivery stream. With the
              // independent control API available, consume each update only there.
              if (stream === "delivery" && !legacyControlStream) return;
              controlUpdated(data);
            } else if (event === "delivery") {
              dispatchAutomationSync({ refresh: true });
            }
            callbacks.current.onEvent(event, data);
          },
        });
      } catch (error) {
        if (error instanceof ApiError && [401, 403, 404, 405].includes(error.status)) {
          if (stream === "control" && [404, 405].includes(error.status)) legacyControlStream = true;
          return;
        }
      }
      if (!disposed) {
        // Also reconcile if the previous attempt failed before its first frame.
        established.current.add(stream);
        reconnects.set(stream, setTimeout(() => void connect(stream), 2000));
      }
    }
    void connect("control");
    void connect("delivery");
    return () => {
      disposed = true;
      for (const controller of controllers.values()) controller.abort();
      for (const reconnect of reconnects.values()) clearTimeout(reconnect);
    };
  }, [scope]);
}
