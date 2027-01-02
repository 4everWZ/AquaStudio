import { useCallback, useEffect, useRef, useState } from "react";
import { apiGet, apiPatch, type ApiComponents } from "@/shared/api/client";
import { errorMessage } from "@/shared/lib/errors";

type Catalog = ApiComponents["schemas"]["PluginListResponse"];
export type State = Catalog["states"][number];
export type Metadata = Catalog["plugins"][number];
const endpoint = "/api/v1/system/plugins";

export function usePlugins() {
  const [catalog, setCatalog] = useState<Catalog>();
  const [failure, setFailure] = useState("");
  const [saving, setSaving] = useState(false);
  const active = useRef(false);
  const pending = useRef<AbortController | null>(null);
  const refresh = useCallback(async () => {
    if (!active.current) return;
    pending.current?.abort();
    const controller = new AbortController();
    pending.current = controller;
    try {
      const data = await apiGet(endpoint, { signal: controller.signal });
      if (!controller.signal.aborted) {
        setCatalog(data);
        setFailure("");
      }
    } catch (e) {
      if (!controller.signal.aborted) {
        setCatalog(undefined);
        setFailure(errorMessage(e));
      }
    } finally {
      if (pending.current === controller) pending.current = null;
    }
  }, []);
  useEffect(() => {
    active.current = true;
    const onFocus = () => { if (!pending.current) void refresh(); };
    void refresh();
    window.addEventListener("tuber:control-sync", refresh);
    window.addEventListener("focus", onFocus);
    return () => {
      active.current = false;
      pending.current?.abort();
      window.removeEventListener("focus", onFocus);
      window.removeEventListener("tuber:control-sync", refresh);
    };
  }, [refresh]);

  const save = async (state: State, patch: { enabled?: boolean; config?: Record<string, unknown> }) => {
    if (!catalog || saving) return;
    setSaving(true);
    try {
      await apiPatch("/api/v1/system/plugins/{domain}/{plugin_id}", {
        pathParams: { domain: state.domain, plugin_id: state.plugin_id },
        body: { ...patch, expected_revision: catalog.revision },
      });
      await refresh();
    } catch (e) {
      await refresh();
      setFailure(errorMessage(e));
    } finally {
      setSaving(false);
    }
  };
  return { catalog, failure, refresh, saving, save };
}
