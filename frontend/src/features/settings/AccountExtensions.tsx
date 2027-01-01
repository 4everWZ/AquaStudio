import { Component, lazy, Suspense, type ComponentType, type ReactNode } from "react";
import { usePlugins } from "./usePlugins";

interface Extension {
  key: string;
  slot: "account";
  Component: ComponentType;
}
const entries = import.meta.glob<{ extension: Extension }>(
  "../../../../src/tuber_studio/plugins/*/frontend/index.tsx",
);
const slots = Object.entries(entries).map(([path, load]) => ({
  path,
  Panel: lazy(async () => {
    const { extension } = await load();
    return { default: ({ active }: { active: Set<string> }) =>
      extension.slot === "account" && active.has(extension.key) ? <extension.Component /> : null };
  }),
}));

class PanelBoundary extends Component<{ children: ReactNode }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() {
    return this.state.failed ? <p role="alert">账号扩展加载失败</p> : this.props.children;
  }
}

export function AccountExtensions() {
  const { catalog, failure } = usePlugins();
  if (!catalog) return failure ? <p role="alert">{failure}</p> : null;
  const active = new Set(catalog.states.filter(s => s.effective).map(s => s.domain + "." + s.plugin_id));
  return slots.map(({ path, Panel }) => (
    <PanelBoundary key={path}><Suspense fallback={null}><Panel active={active} /></Suspense></PanelBoundary>
  ));
}
