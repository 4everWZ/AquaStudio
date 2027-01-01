import { useId, useRef, useState } from "react";
import { apiGet } from "@/shared/api/client";
import { errorMessage } from "@/shared/lib/errors";
import type { AgentTaskActivityResponse, CreativeEdition, CreativeGoalRun, OpenedArtifactRef } from "./types";

type Version = Pick<CreativeEdition, "task_revision" | "edition" | "author_name">;

interface Props {
  value: OpenedArtifactRef | null;
  onChange: (reference: OpenedArtifactRef | null) => void;
  available?: boolean;
  busy: boolean;
  runs: CreativeGoalRun[];
}

export function GoalEditionPicker({ value, onChange, available, busy, runs }: Props) {
  const listId = useId();
  const request = useRef(0);
  const [choosing, setChoosing] = useState(false);
  const [recent, setRecent] = useState<Pick<CreativeGoalRun, "id" | "goal">[]>([]);
  const [identity, setIdentity] = useState("");
  const [versions, setVersions] = useState<Version[]>([]);
  const [notice, setNotice] = useState("");
  const [loading, setLoading] = useState(false);
  const candidates = [...new Map([...runs, ...recent].map(run => [run.id, run])).values()];

  async function choose() {
    setChoosing(true);
    setIdentity(value?.task_id || "");
    setVersions([]);
    setNotice("");
    const current = ++request.current;
    try {
      const response = await apiGet<"/api/v1/agent/tasks", AgentTaskActivityResponse>("/api/v1/agent/tasks", {});
      if (request.current === current) setRecent(response.tasks || []);
    } catch (error) {
      if (request.current === current) setNotice(errorMessage(error));
    }
  }

  async function loadVersions() {
    const target = identity.trim();
    const current = ++request.current;
    setVersions([]);
    setLoading(true);
    setNotice("");
    try {
      const rows = await apiGet<"/api/v1/agent/tasks/{identity}/artifacts", Version[]>(
        "/api/v1/agent/tasks/{identity}/artifacts", { pathParams: { identity: target } },
      );
      if (request.current !== current) return;
      setVersions(rows);
      if (!rows.length) setNotice("此任务没有保存的成果版本。");
    } catch (error) {
      if (request.current === current) setNotice(errorMessage(error));
    } finally {
      if (request.current === current) setLoading(false);
    }
  }

  function close() {
    ++request.current;
    setChoosing(false);
    setLoading(false);
  }

  return (
    <fieldset disabled={busy}>
      <legend>对比材料：关联一份已保存成果（可选）</legend>
      {value && (
        <>
          <p className="hint">
            {candidates.find(item => item.id === value.task_id)?.goal || value.task_id}
            {" · r" + value.task_revision + " v" + value.edition}
            {available === false ? " · 原授权已失效，请重新选择" : available === true ? " · 已授权本次工作" : " · 保存授权时核验"}
          </p>
          <button type="button" onClick={() => { close(); onChange(null); }}>取消关联</button>
        </>
      )}
      {!choosing ? (
        <button type="button" onClick={() => void choose()}>{value ? "重新选择成果" : "选择既有成果"}</button>
      ) : (
        <>
          <label>
            既有任务（选近期任务或填写任务 ID）
            <input list={listId} value={identity} onChange={event => {
              ++request.current;
              setIdentity(event.target.value);
              setVersions([]);
              setLoading(false);
              setNotice("");
            }} />
            <datalist id={listId}>
              {candidates.map(run => <option key={run.id} value={run.id} label={run.goal} />)}
            </datalist>
          </label>
          <button type="button"
            disabled={loading || !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(identity.trim())}
            onClick={() => void loadVersions()}>读取成果版本</button>
          {versions.map(row => (
            <button key={row.task_revision + ":" + row.edition} type="button" onClick={() => {
              onChange({ task_id: identity.trim(), task_revision: row.task_revision, edition: row.edition });
              close();
            }}>
              使用 r{row.task_revision} v{row.edition}{row.author_name ? " · " + row.author_name : ""}
            </button>
          ))}
          <button type="button" onClick={close}>返回关联设置</button>
          {notice && <p className="hint" role="status">{notice}</p>}
        </>
      )}
    </fieldset>
  );
}
