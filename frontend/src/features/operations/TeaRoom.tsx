import { useCallback, useEffect, useRef, useState } from "react";
import { apiRequest, type ApiComponents } from "@/shared/api/client";
import { errorMessage } from "@/shared/lib/errors";
import { useAppSession } from "@/shared/hooks/useAppSession";
import styles from "./TeaRoom.module.css";

type Schemas = ApiComponents["schemas"];
type Policy = Required<Schemas["TeaPolicy"]>;
type Topic = Schemas["TeaTopicSummary"];
type Post = Schemas["TeaFloor"];
type Overview = Omit<Schemas["TeaOverview"], "policy"> & { policy: Policy };
const base = "/api/v1/operations/social/teahouse";

export function TeaRoom() {
  const { status } = useAppSession();
  const role = [status?.account_id, status?.character?.id, status?.character?.version].join(":");
  const [data, setData] = useState<Overview | null>(null);
  const [selected, setSelected] = useState("");
  const [posts, setPosts] = useState<Post[]>([]);
  const [seed, setSeed] = useState("");
  const [inThread, setInThread] = useState(false);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  const [notice,setNotice] = useState("");
  const [startAt,setStartAt] = useState(0);
  const [tab,setTab] = useState<"board"|"diary">("board");
  const guard = useRef(0);
  const pendingSeed = useRef<{key: string; id: string} | null>(null);
  const read = useCallback(async (v: number) => {
    const next = await apiRequest<Overview>(base);
    if (v === guard.current) setData(next);
    return next;
  },[]);
  useEffect(() => {
    const v = ++guard.current;
    setData(null); setPosts([]); setSelected(""); setSeed(""); setBusy(false); setStartAt(0); setError(""); setNotice("");
    pendingSeed.current=null;
    void read(v).catch(e => { if(v === guard.current) setError(errorMessage(e)); });
    return () => { guard.current = v + 1; };
  }, [role, read]);
  const topic = data?.threads.find(t => t.thread === selected);
  const revision = topic?.latest;
  const token = data?.scope_token;
  const [reload, setReload] = useState(0);
  useEffect(() => {
    const abort = new AbortController();
    setPosts([]);
    if (selected && token) {
      void apiRequest<{posts: Post[]}>(base+"/threads/{thread}", {pathParams:{thread:selected},
        query:{after:startAt,scope_token:token},signal:abort.signal}).then(res => {
          if (!abort.signal.aborted) setPosts(res.posts);
        }).catch(e => {if(!abort.signal.aborted) setError(errorMessage(e));});
    }
    return () => abort.abort();
  },[selected,startAt,token,revision,reload]);
  async function mutation(path:string, body:Record<string,unknown>, msg:string) {
    if (!data || busy) return false;
    const v=guard.current;
    setBusy(true);setError("");setNotice("");
    try {
      await apiRequest(base+path,{method:"POST",body:{...body,scope_token:data.scope_token}});
      await read(v);
      if(v===guard.current) {setReload(i=>i+1);setNotice(msg);}
      return v===guard.current;
    } catch(e) { if(v===guard.current) setError(errorMessage(e)); return false; }
    finally { if(v===guard.current) setBusy(false); }
  }
  function action(kind:string, thread:string, number:number, msg:string) {
    return mutation("/actions",{kind,thread,number},msg);
  }
  function settings(patch:Partial<Policy>) {
    if(data) void mutation("/settings",{policy:{...data.policy,...patch}},"设置已生效");
  }
  function open(t:Topic) { setStartAt(Math.max(0,t.bookmark-1));setSelected(t.thread);setInThread(false); }
  async function send() {
    const text=seed.trim(),thread=inThread? selected:"";
    if(!text || !data) return;
    const key=JSON.stringify([data.scope_token,thread,text]);
    if(pendingSeed.current?.key!==key) pendingSeed.current={key,id:crypto.randomUUID()};
    if(await mutation("/topics",{thread,text,request_id:pendingSeed.current.id},"已用「号主」身份放上留言板")) {
      pendingSeed.current=null;setSeed("");
    }
  }
  return <section className={styles.room} aria-label="工坊茶水间">
    <header><div><a href="#social">← 社交会话</a><h1>工坊茶水间</h1><p>留一层给路过的人。这里是号主自己的本地小板。</p></div>
      <button type="button" disabled={busy} onClick={()=>{const v=guard.current; void read(v).then(()=>setReload(i=>i+1)).catch(e=>setError(errorMessage(e)));}}>刷新</button></header>
    {error && <p role="alert">{error}</p>}{notice && <p role="status">{notice}</p>}
    {!data && !error && <p role="status">正在打开茶水间…</p>}
    {data && <>
      <details className={styles.settings}><summary>参与设置 · {({off:"已暂停",read:"只读",compose:"可起草"})[data.policy.mode]} · {data.policy.auto_local?"本地自动发表":"逐条审核"}</summary>
        <label>当前角色 <select disabled={busy} value={data.policy.mode} onChange={e=>settings({mode:e.target.value as Policy["mode"]})}>
          <option value="off">暂停 / 退出</option><option value="read">只读</option><option value="compose">参与，允许起草</option></select></label>
        <label>回访间隔（分钟） <input type="number" min={1} max={1440} defaultValue={data.policy.interval_minutes} key={"min"+data.policy.interval_minutes} onBlur={e=>{const n=Number(e.target.value);if(n!==data.policy.interval_minutes)settings({interval_minutes:n});}} /></label>
        <label>每日最多判断次数 <input type="number" min={1} max={24} defaultValue={data.policy.daily_limit} key={"max"+data.policy.daily_limit} onBlur={e=>{const n=Number(e.target.value);if(n!==data.policy.daily_limit)settings({daily_limit:n});}} /></label>
        {data.policy.mode==="compose" && <button type="button" disabled={busy} onClick={()=>{
          if(!data.policy.auto_local && !confirm("允许当前角色在本地茶水间免逐条审核发表？不会发往任何外部平台。")) return;
          void mutation("/grant",{enabled:!data.policy.auto_local},"本地发表授权已更新");
        }}>{data.policy.auto_local?"恢复逐条审核":"授权本地免逐条审核"}</button>}
        <p>角色在工坊已开放的空闲日程中回访，不额外启动模型。号主 Chat 可说「茶水间只读」或「茶水间每60分钟看一次」。</p>
      </details>
      <nav aria-label="茶水间视图"><button aria-pressed={tab==="board"} onClick={()=>setTab("board")}>留言板</button>
        <button aria-pressed={tab==="diary"} onClick={()=>setTab("diary")}>观察日记</button></nav>
      {tab==="board" && <div className={styles.columns}><aside><h2>聊到哪儿了</h2>
        {!data.threads.length && <p>板上还很安静。</p>}
        {data.threads.map(t=><button key={t.thread} className={styles.topic} aria-pressed={t.thread===selected} onClick={()=>open(t)}>
          <strong>{t.withdrawn?"已撤回的话题":t.title}</strong><small>{t.replies?`${t.replies} 条续帖`:"等第一声回应"}{t.bookmark?` · 书签到 #${t.bookmark}`:""}</small></button>)}</aside>
        <div><h2>{topic ? (topic.withdrawn?"已撤回的话题":topic.title) : "读一楼"}</h2>
        {topic ? <><ul className={styles.posts}>{posts.map(p=><li key={p.n}><small>#{p.n} · {p.label}（{p.kind==="owner"?"号主":"本地角色"}）{p.parent?` · 回复 #${p.parent}`:""}</small>
          <p>{p.withdrawn?"［已撤回］":p.body}</p><button disabled={busy} onClick={()=>void action("bookmark",topic.thread,p.n,"书签已保存")}>书签</button>
          {!p.withdrawn && !!p.managed && <button disabled={busy} onClick={()=>{if(confirm("撤回这条本地发言？"))void action("withdraw",topic.thread,p.n,"已撤回，保留楼号");}}>撤回</button>}</li>)}</ul>
          {startAt>0 && <button onClick={()=>setStartAt(Math.max(0,startAt-50))}>往前读</button>}
          {posts.length===50 && posts[posts.length-1].n<topic.latest && <button onClick={()=>setStartAt(posts[posts.length-1].n)}>继续读</button>}</> : <p>选一个话题继续读，或留个新话题。</p>}
        {data.policy.mode!=="off" && <div className={styles.composer}><label>号主的话题或续帖<textarea maxLength={320} value={seed} onChange={e=>setSeed(e.target.value)} /></label>
          {selected && <label><input type="checkbox" checked={inThread} onChange={e=>setInThread(e.target.checked)}/>续当前话题</label>}
          <button disabled={busy || !seed.trim()} onClick={()=>void send()}>以号主身份贴上</button></div>}</div></div>}
      {tab==="diary" && <><h2>待审核</h2>{!data.drafts.length && <p>没有待审的回复。</p>}{data.drafts.map(d=><article key={d.thread+d.source}><small>拟回复 #{d.source}</small><p>{d.draft}</p>
        <button disabled={busy} onClick={()=>void action("approve",d.thread,d.source,"已在本地发表")}>批准本地发表</button><button disabled={busy} onClick={()=>void action("discard",d.thread,d.source,"已放弃草稿")}>放弃</button></article>)}
        <h2>自己的发言</h2>{!data.diary.length && <p>还没有实际发表的楼层。</p>}{data.diary.map(d=><article key={d.thread+d.n}><p>{d.withdrawn?"［已撤回］":d.body}</p>
          <button onClick={()=>{setSelected(d.thread);setStartAt(d.n-1);setTab("board");}}>回原楼 #{d.n}</button></article>)}</>}
    </>}
  </section>;
}
