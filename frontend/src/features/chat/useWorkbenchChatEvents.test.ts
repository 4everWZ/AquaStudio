import { act, renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { subscribeAgentChatEvents, subscribeControlEvents } from "@/shared/api/sse";
import type { ChatEventListener } from "./CompanionContext";
import { useWorkbenchChatEvents } from "./useWorkbenchChatEvents";

vi.mock("@/shared/api/sse", () => ({
  subscribeAgentChatEvents: vi.fn(),
  subscribeControlEvents: vi.fn(),
}));

afterEach(() => {
  vi.useRealTimers();
  vi.resetAllMocks();
});

it("keeps one connection per stream, reconciles gaps and discards retired scope events", async () => {
  vi.useFakeTimers();
  const control = vi.mocked(subscribeControlEvents);
  const delivery = vi.mocked(subscribeAgentChatEvents);
  const sync = vi.fn();
  const current = vi.fn();
  const hold = () => new Promise<void>(() => {});
  let disconnect!: () => void;
  control.mockImplementation(hold).mockImplementationOnce(() => new Promise<void>(resolve => { disconnect = resolve; }));
  delivery.mockImplementation(hold);
  window.addEventListener("tuber:control-sync", sync);
  const view = renderHook<void, { scope: string; listener: ChatEventListener }>(
    ({ scope, listener }) => useWorkbenchChatEvents(vi.fn(), listener, scope),
    { initialProps: { scope: "one", listener: vi.fn() } },
  );
  try {
    const firstControl = control.mock.calls[0][0];
    const firstDelivery = delivery.mock.calls[0][0];
    firstControl.onEvent("ready", {});
    firstDelivery.onEvent("ready", {});
    expect(sync).not.toHaveBeenCalled();
    view.rerender({ scope: "one", listener: current });
    expect(control).toHaveBeenCalledTimes(1);
    expect(delivery).toHaveBeenCalledTimes(1);
    firstDelivery.onEvent("control_updated", {});
    expect(sync).not.toHaveBeenCalled();
    firstDelivery.onEvent("delivery", { request_id: "a" });
    expect(current).toHaveBeenCalledTimes(1);
    await act(async () => {
      disconnect();
      await vi.advanceTimersByTimeAsync(2000);
    });
    expect(control).toHaveBeenCalledTimes(2);
    expect(delivery).toHaveBeenCalledTimes(1);
    control.mock.calls[1][0].onEvent("ready", {});
    expect(sync).toHaveBeenCalledTimes(1);
    view.rerender({ scope: "two", listener: current });
    expect(firstDelivery.signal?.aborted).toBe(true);
    firstDelivery.onEvent("delivery", { request_id: "old" });
    expect(current).toHaveBeenCalledTimes(1);
    delivery.mock.calls[1][0].onEvent("ready", {});
    expect(current).toHaveBeenLastCalledWith("ready", {});
    expect(sync).toHaveBeenCalledTimes(1);
    control.mock.calls[2][0].onEvent("ready", {});
    expect(sync).toHaveBeenCalledTimes(2);
  } finally {
    view.unmount();
    window.removeEventListener("tuber:control-sync", sync);
  }
  expect(control.mock.calls[2][0].signal?.aborted).toBe(true);
});
