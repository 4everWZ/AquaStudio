import { useState } from "react";
import type { Metadata, State, usePlugins } from "./usePlugins";
import styles from "./PluginsPage.module.css";

type Save = ReturnType<typeof usePlugins>["save"];
interface Field {
  type: string;
  title?: string;
  enum?: (string | number)[];
  minimum?: number;
  maximum?: number;
  default?: unknown;
}

function SchemaFields({ meta, state, save, saving }: {
  meta: Metadata; state: State; save: Save; saving: boolean;
}) {
  const schema = meta.config_schema as { properties?: Record<string, Field>; required?: string[] };
  const fields = Object.entries(schema?.properties ?? {});
  if (!fields.length || state.risk_tier === "T2") return null;
  if (fields.some(([, f]) => !["boolean", "integer", "number", "string"].includes(f.type))) {
    return <p className="hint">此配置需要专用编辑器。</p>;
  }
  return <form className={styles.fields} onSubmit={event => {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    const config: Record<string, unknown> = {};
    for (const [name, field] of fields) {
      const value = values.get(name);
      if (field.type === "boolean") config[name] = values.has(name);
      else if (value !== "" && value !== null) config[name] = field.type === "string" ? value : Number(value);
    }
    void save(state, { config });
  }}>
    {fields.map(([name, field]) => {
      const current = state.config[name] ?? field.default;
      const props = { name, required: schema.required?.includes(name), defaultValue: String(current ?? "") };
      return <label key={name}>
        {field.title || name}
        {field.type === "boolean"
          ? <input type="checkbox" name={name} defaultChecked={current === true} />
          : field.enum
            ? <select {...props}>{field.enum.map(v => <option key={v} value={v}>{v}</option>)}</select>
            : <input {...props} type={field.type === "string" ? "text" : "number"}
                step={field.type === "integer" ? 1 : "any"} min={field.minimum} max={field.maximum} />}
      </label>;
    })}
    <button disabled={saving} className="win-btn">保存配置</button>
  </form>;
}

const keyOf = (m: Metadata) => m.domain + "." + m.id;
const healthName = { ready: "正常", degraded: "已降级", disabled: "未启用", error: "故障" };

export function PluginsPage({ catalog, failure, refresh, saving, save }: ReturnType<typeof usePlugins>) {
  const [query, setQuery] = useState("");
  const [domain, setDomain] = useState("");
  const [status, setStatus] = useState("");
  const [confirm, setConfirm] = useState("");
  const plugins = catalog?.plugins ?? [];
  const states = new Map(catalog?.states.map(s => [s.domain + "." + s.plugin_id, s]));
  const health = new Map(catalog?.health.map(s => [s.domain + "." + s.plugin_id, s]));
  const names = new Map(plugins.map(m => [keyOf(m), m.name]));
  const display = (keys: string[]) => keys.map(k => names.get(k) ?? k).join("、");
  const matching = (m: Metadata) => {
    const state = states.get(keyOf(m));
    const diagnostic = health.get(keyOf(m))?.status;
    return (!domain || m.domain === domain)
      && [m.name, keyOf(m), m.description, ...(m.capabilities ?? [])].join(" ").toLowerCase().includes(query.toLowerCase().trim())
      && (!status || (status === "error" ? diagnostic === "degraded" || diagnostic === "error"
        : state?.effective === (status === "on")));
  };
  const filtered = Boolean(query || status || domain);
  const matches = plugins.filter(matching);
  const visible = new Set(matches.map(keyOf));
  for (const m of matches) {
    let key = m.parent;
    while (key && !visible.has(key)) {
      visible.add(key);
      key = plugins.find(p => keyOf(p) === key)?.parent;
    }
  }

  function row(meta: Metadata): React.ReactNode {
    const key = keyOf(meta);
    const state = states.get(key);
    if (!visible.has(key) || !state) return null;
    const children = plugins.filter(p => p.parent === key && visible.has(keyOf(p)));
    const h = health.get(key);
    const problem = h?.status === "degraded" || h?.status === "error";
    const preview = confirm === catalog?.revision + key;
    const item = <div className={styles.entry}>
      <div className={styles.line}>
        <div className={styles.info}>
          <strong>{meta.name}</strong>
          <span className={problem ? "error-text" : "hint"}>
            {state.blocked_by || (state.effective ? "已生效" : "未生效")} · {h ? healthName[h.status] : "未知"}
          </span>
        </div>
        {state.risk_tier === "T2"
          ? <a className="win-link-btn" href={state.settings_href || "#accounts"}>专用设置</a>
          : <button className="win-btn" role="switch" aria-checked={state.preferred}
              aria-label={meta.name} disabled={saving} onClick={() => {
                if (state.preferred) setConfirm(catalog?.revision + key);
                else void save(state, { enabled: true });
              }}>{state.preferred ? "已开启" : "已关闭"}</button>}
      </div>
      {preview && <div className={styles.preview}>
        <p>停用「{meta.name}」后将阻止相关新执行，已提交的操作仍需核对回执。</p>
        <p>受影响的能力 {display(state.impact) || meta.name}</p>
        <p>需要重新审核的待发任务 {state.pending_operations.join("、") || "无"}</p>
        <p>撤销授权 {display(state.revocations) || "无"}</p>
        <button className="win-btn danger" disabled={saving} onClick={() => {
          setConfirm(""); void save(state, { enabled: false });
        }}>确认停用</button>{" "}
        <button className="win-btn" onClick={() => setConfirm("")}>取消</button>
      </div>}
      <details>
        <summary className="hint">{meta.domain} · v{meta.version} · {state.risk_tier} · 详情与配置</summary>
        <p>{meta.description || key}</p>
        <p className="hint">{key} 能力 {(meta.capabilities ?? []).join("、") || "无"} 依赖 {display(meta.requires ?? []) || "无"}</p>
        {(h?.last_error || h?.reason) && <p className="error-text">{h.last_error || h.reason}</p>}
        <SchemaFields key={catalog?.revision} {...{ state, meta, saving, save }} />
      </details>
    </div>;
    return <article key={key} className={styles.row}>{item}
      {children.length > 0 && <details key={String(filtered)} open={filtered || undefined}>
        <summary>子插件 · {children.length}</summary>
        <div className={styles.children}>{children.map(row)}</div>
      </details>}
    </article>;
  }

  return <section data-section="plugins" className="win-page-view">
    <div className="page-heading win-heading">
      <h1>插件管理</h1>
      <button className="win-btn" onClick={() => void refresh()}>刷新</button>
    </div>
    <div className={styles.filters}>
      <input aria-label="搜索插件" placeholder="搜索名称、标识或能力" value={query} onChange={e => setQuery(e.target.value)} />
      <select aria-label="领域" value={domain} onChange={e => setDomain(e.target.value)}>
        <option value="">所有领域</option>
        {catalog?.domains.map(d => <option key={d}>{d}</option>)}
      </select>
      <select aria-label="状态" value={status} onChange={e => setStatus(e.target.value)}>
        <option value="">全部状态</option>
        <option value="on">已生效</option>
        <option value="off">未生效</option>
        <option value="error">运行异常</option>
      </select>
    </div>
    {failure && <p role="alert" className="error-text">{failure}</p>}
    {catalog ? <>
      <p className="hint">{matches.length} 个插件 · 开关保存偏好，实际状态取决于上级、依赖与授权。</p>
      {plugins.filter(m => !m.parent).sort((a, b) => Number(Boolean(b.capabilities?.includes("platform"))) -
        Number(Boolean(a.capabilities?.includes("platform")))).map(row)}
    </> : !failure && <p role="status">正在读取插件…</p>}
  </section>;
}
