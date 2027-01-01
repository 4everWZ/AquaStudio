import { useState } from "react";
import type { components } from "@/shared/api/schema";
import { emitNotice, errorMessage } from "@/shared/lib/errors";
import { safeHttpsUrl, videoRequest, type VideoJobRecord } from "./videoStudioTypes";

type Brief = components["schemas"]["PackagingBrief"];
type Audience = components["schemas"]["PackagingOptions"]["audience"];

export function VideoPackagingEditor({ job, disabled, onSaved }: {
  job: VideoJobRecord; disabled: boolean; onSaved: () => Promise<void>;
}) {
  const [title, setTitle] = useState(job.plan?.title || job.title || "");
  const [summary, setSummary] = useState(job.plan?.summary || "");
  const [tags, setTags] = useState((job.plan?.tags || []).join(", "));
  const [version, setVersion] = useState(job.review?.version || "");
  const [audience, setAudience] = useState<Audience>("creators");
  const [brief, setBrief] = useState<Brief | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const uri = "/api/v1/operations/videos/" + encodeURIComponent(job.id);
  const locked = disabled || busy;
  const labels = tags.split(/[,，\n]/).map(x => x.trim()).filter(Boolean);
  const summaryCount = Array.from(summary).length;
  async function recommend(discover: boolean) {
    setError(""); setBusy(true);
    try {
      const result = await videoRequest<Brief>(uri + "/publication-brief", {
        method: "POST", body: { audience, discover_activities: discover },
      });
      setBrief(result);
    } catch (e) { setError(errorMessage(e)); }
    finally { setBusy(false); }
  }
  async function save() {
    setError("");
    if (!title.trim() || !summary.trim() || summaryCount > 250 || labels.length < 1 || labels.length > 10
       || labels.some(t => Array.from(t).length > 20 || t.startsWith("#"))
       || new Set(labels.map(t => t.toLowerCase())).size !== labels.length) {
      setError("请填写标题、250 字以内的简介，以及 1–10 个不重复的普通标签（每个 ≤20 字）。"); return;
    }
    setBusy(true);
    try {
      const result = await videoRequest<{version: string}>(uri + "/publication-metadata", {
        method: "PUT", body: {job_id: job.id, expected_version: version, title, summary, tags: labels},
      });
      setVersion(result.version); setBrief(null); emitNotice("投稿文案已保存，未发布。"); await onSaved();
    } catch (e) { setError(errorMessage(e)); }
    finally { setBusy(false); }
  }
  return <section aria-label="投稿前策划" style={{ display: "grid", gap: 8 }}>
    <strong>稿件元数据（发布前可微调）</strong>
    <div className="actions">
      <label>观众 <select value={audience} disabled={locked} onChange={e => {
        setAudience(e.target.value as Audience); setBrief(null);
      }}>
        <option value="creators">创作者</option><option value="developers">开发者</option>
        <option value="general">第一次看的观众</option>
      </select></label>
      <button type="button" onClick={() => void recommend(false)} disabled={locked}>按分镜拟投稿文案</button>
      <button type="button" onClick={() => void recommend(true)} disabled={locked}>查公开活动</button>
    </div>
    {brief && <>
      {brief.options.map(option => <div key={option.angle}>
        <strong>{option.angle} · {option.title}</strong>
        <p style={{whiteSpace:"pre-line"}}>{option.summary}</p>
        <small>依据：{option.evidence.join("、")}</small>{" "}
        <button type="button" onClick={() => {
          setTitle(option.title); setSummary(option.summary); setVersion(brief.version);
        }} disabled={locked}>用这组文案</button>
      </div>)}
      <div>建议普通标签（按受众排序，点击增减）：{brief.tags.map(tag => {
        const selected = labels.some(x => x.toLowerCase() === tag.label.toLowerCase());
        return <button type="button" key={tag.label} aria-pressed={selected} title={"片中依据：" + tag.evidence}
          disabled={locked || !selected && labels.length >= 10} onClick={() => {
            setTags((selected ? labels.filter(x => x.toLowerCase() !== tag.label.toLowerCase())
              : [...labels, tag.label]).join(", "));
          }}>{tag.label}</button>;
      })}</div>
      {brief.excluded.length > 0 && <small>未被选入建议的原标签：{brief.excluded.join("、")}。可在下方自行取舍。</small>}
      {brief.activities.status !== "not_requested" && <div>
        <strong>活动目录 · {brief.activities.examined} 条</strong>
        {brief.activities.checked_at && <small> 核查于 {new Date(brief.activities.checked_at).toLocaleString("zh-CN", {timeZone: "Asia/Shanghai"})}（北京时间）</small>}
        {brief.activities.status === "unavailable" ? <p>公开目录暂不可读，可在官方活动页手动核对。</p>
          : (brief.activities.leads ?? []).length === 0 && <p>本次查到的活动里没有具体主题相符的候选。</p>}
        {brief.activities.status === "partial" && <p>只取得部分目录。</p>}
        {(brief.activities.leads ?? []).map(a => <p key={a.url}>
          <a href={safeHttpsUrl(a.url) || undefined} target="_blank" rel="noreferrer">{a.name}</a>
          {" · " + a.matched.join("、")}；目录展示至 {new Date(a.listing_until).toLocaleString("zh-CN", {timeZone:"Asia/Shanghai"})}（北京时间）。
          请打开规则核对征稿截止和账号资格。
        </p>)}
        {(brief.activities.rules ?? []).map(rule => <details key={rule.url} open>
          <summary>{rule.name} · {rule.decision === "incompatible" ? "成片不符合" : "需人工确认"}</summary>
          <a href={safeHttpsUrl(rule.url) || undefined} target="_blank" rel="noreferrer">正式规则（{rule.reviewed} 核）</a>
          <p>官方活动话题：{rule.topic}</p>
          <ul>{rule.checks.map((c, i) => <li key={i}>
            {c.outcome === "pass" ? "符合" : c.outcome === "fail" ? "不符" : "待核"} · {c.criterion}：{c.detail}
          </li>)}</ul>
        </details>)}
        <a href={brief.activities.directory} target="_blank" rel="noreferrer">官方活动目录</a>
      </div>}
      {brief.notes.map(note => <small key={note}>{note}</small>)}
      <a href={brief.declaration_url} target="_blank" rel="noreferrer">B站创作声明说明</a>
    </>}
    {error && <p role="alert">{error}</p>}
    <label>标题（≤80 字）<input style={{width:"100%"}} value={title} maxLength={80}
      onChange={e => setTitle(e.target.value)} /></label>
    <label>简介（{summaryCount}/250）<textarea style={{width:"100%"}} rows={4}
      value={summary} onChange={e => setSummary(e.target.value)} /></label>
    <label>标签（逗号分隔）<input style={{width:"100%"}} value={tags}
      onChange={e => setTags(e.target.value)} /></label>
    <div><button type="button" disabled={locked} onClick={() => void save()}>保存元数据</button></div>
  </section>;
}
