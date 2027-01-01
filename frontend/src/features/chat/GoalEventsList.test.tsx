import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { GoalEventsList } from "./GoalEventsList";

afterEach(() => vi.unstubAllGlobals());

it("saves exact compound comment conditions and revokes a consumed one-shot grant", async () => {
  const path = "/api/v1/agent/tasks/goal-1/goal/comment-events";
  const initial = { account: "account-1", character: "aqua", epoch: 3, enabled: false, revision: 7 };
  const expected = { resource: "dynamic:12345", root_id: "5678", revision: 7, epoch: 3,
    author_uid: "1234", contains_all: ["训练结果", "波形"], require_https_link: true, after_reply: "整理结果" };
  const requests: { method: string; url: string; body?: unknown }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input), method = init?.method || "GET";
    if (!url.startsWith(path)) throw new Error(url);
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    requests.push({ method, url, body });
    const state = method === "GET" ? initial : method === "PUT" ? { ...initial, ...expected,
      revision: 8, enabled: false } : { ...initial, revision: 9, enabled: false, after_reply: null };
    return new Response(JSON.stringify(state), { headers: { "Content-Type": "application/json" } });
  }));
  render(<GoalEventsList goal={{ id: "goal-1", title: "检查结果", closed: false, runs: [] }} onEditingChange={vi.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: "评论事件跟踪" }));
  fireEvent.change(await screen.findByLabelText("视频 BV 号或动态目标"), { target: { value: "dynamic:12345" } });
  fireEvent.change(screen.getByLabelText("评论根 ID"), { target: { value: "5678" } });
  fireEvent.change(screen.getByLabelText("评论者 UID（可选）"), { target: { value: "1234" } });
  fireEvent.change(screen.getByLabelText(/必须全部包含的原文关键词/), { target: { value: "训练结果\n波形" } });
  fireEvent.click(screen.getByLabelText("必须含 HTTPS 链接"));
  fireEvent.change(screen.getByLabelText(/条件满足后交办的私有文本工作/), { target: { value: "整理结果" } });
  fireEvent.click(screen.getByRole("button", { name: "授权跟踪此评论楼" }));
  await waitFor(() => expect(requests[1]).toMatchObject({ method: "PUT", body: expected }));
  const revoke = await screen.findByRole("button", { name: "撤销跟踪及未完成的事件工作" });
  fireEvent.click(revoke);
  await waitFor(() => expect(requests[2]).toMatchObject({ method: "DELETE", url: `${path}?revision=8` }));
  await waitFor(() => expect(revoke).not.toBeVisible());
});
it.each(["inbox", "comment"])("explicitly selects the old edition for a %s watch and removes it", async (kind) => {
  const task = "ab123456-1234-4832-9234-123456789012";
  const path = "/api/v1/agent/tasks/goal-1/goal/" + (kind === "inbox" ? "events" : "comment-events");
  const initial = { account: "account-1", character: "aqua", epoch: 3, enabled: false, revision: 7 };
  const writes: Record<string, unknown>[] = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input), method = init?.method || "GET";
    const json = (v: unknown) => new Response(JSON.stringify(v), { headers: { "Content-Type": "application/json" } });
    if (url === "/api/v1/agent/tasks") return json({ tasks: [{ id: task, goal: "独立旧方案" }] });
    if (url === "/api/v1/agent/tasks/" + task + "/artifacts") {
      return json([{ task_revision: 1, edition: 2 }, { task_revision: 1, edition: 1 }]);
    }
    if (url !== path) throw new Error(url);
    if (method === "GET") return json(initial);
    const body = JSON.parse(String(init?.body));
    writes.push(body);
    return json({ ...initial, ...body, revision: 7 + writes.length, enabled: true,
      prior_artifact: body.prior_artifact || null, prior_artifact_available: Boolean(body.prior_artifact) });
  }));
  render(<GoalEventsList goal={{ id: "goal-1", title: "跟进材料", closed: false, runs: [] }} onEditingChange={vi.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: kind === "inbox" ? "来信事件跟踪" : "评论事件跟踪" }));
  if (kind === "inbox") {
    fireEvent.change(await screen.findByLabelText("发送者 UID"), { target: { value: "200" } });
    fireEvent.change(screen.getByLabelText(/来信后交办的私有文本工作/), { target: { value: "和旧方案对比" } });
  } else {
    fireEvent.change(await screen.findByLabelText("视频 BV 号或动态目标"), { target: { value: "dynamic:123" } });
    fireEvent.change(screen.getByLabelText("评论根 ID"), { target: { value: "55" } });
    fireEvent.change(screen.getByLabelText(/条件满足后交办的私有文本工作/), { target: { value: "和旧方案对比" } });
  }
  fireEvent.click(screen.getByRole("button", { name: "选择既有成果" }));
  fireEvent.change(await screen.findByLabelText(/既有任务/), { target: { value: task } });
  fireEvent.click(screen.getByRole("button", { name: "读取成果版本" }));
  fireEvent.click(await screen.findByRole("button", { name: "使用 r1 v1" }));
  expect(screen.getByText(/r1 v1/)).toBeVisible();
  const save = screen.getByRole("button", { name: kind === "inbox" ? "授权跟踪此 UID" : "授权跟踪此评论楼" });
  fireEvent.click(save);
  await waitFor(() => expect(writes[0]?.prior_artifact).toEqual({ task_id: task, task_revision: 1, edition: 1 }));
  await screen.findByText(/已授权本次工作/);
  fireEvent.click(screen.getByRole("button", { name: "取消关联" }));
  fireEvent.click(save);
  await waitFor(() => expect(writes[1]).not.toHaveProperty("prior_artifact"));
});
