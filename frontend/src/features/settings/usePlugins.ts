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
  const generation = useRef(0);
  const refresh = useCallback(async () => {
    const seq = ++generation.current;
    try {
      const data = await apiGet(endpoint);
      if (generation.current === seq) {
        setCatalog(data);
        setFailure("");
      }
    } catch (e) {
      if (generation.current === seq) {
        setCatalog(undefined);
        setFailure(errorMessage(e));
      }
    }
  }, []);
  useEffect(() => {
    void refresh();
    window.addEventListener("tuber:control-sync", refresh);
    window.addEventListener("focus", refresh);
    return () => {
      window.removeEventListener("focus", refresh);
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
