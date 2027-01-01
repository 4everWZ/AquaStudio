export const TASK_STATES: Record<string, string> = {
  queued: "等待执行",
  scheduled: "已预约",
  running: "进行中",
  waiting: "等待工具结果",
  awaiting_approval: "等待确认",
  needs_input: "等待你的答复",
  completed: "已完成",
  cancelled: "已停止",
  failed: "未完成",
  paused: "已暂停",
};
