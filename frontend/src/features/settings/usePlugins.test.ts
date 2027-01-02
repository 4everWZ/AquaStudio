import { act, renderHook, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { usePlugins } from "./usePlugins";

it("keeps a pending load on focus but retires stale reads on control changes and exit", async () => {
  const signals: AbortSignal[] = [];
  const complete: ((value: Response) => void)[] = [];
  vi.stubGlobal("fetch", vi.fn((_url: string, init: RequestInit) => {
    signals.push(init.signal!);
    return new Promise<Response>(resolve => complete.push(resolve));
  }));
  const view = renderHook(usePlugins);
  try {
    act(() => { window.dispatchEvent(new Event("focus")); });
    expect(signals).toHaveLength(1);
    act(() => { window.dispatchEvent(new Event("tuber:control-sync")); });
    expect(signals[0].aborted).toBe(true);
    expect(signals[1].aborted).toBe(false);
    complete[1](Response.json({ revision: "new" }));
    await waitFor(() => expect(view.result.current.catalog?.revision).toBe("new"));
    await act(async () => { complete[0](Response.json({ revision: "old" })); });
    expect(view.result.current.catalog?.revision).toBe("new");
    act(() => { window.dispatchEvent(new Event("focus")); });
    expect(signals).toHaveLength(3);
  } finally {
    view.unmount();
    vi.unstubAllGlobals();
  }
  expect(signals[2].aborted).toBe(true);
});
