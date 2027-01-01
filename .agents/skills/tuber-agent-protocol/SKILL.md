---
name: tuber-agent-protocol
description: 修改工具、委派、执行事件、成果或子代理恢复时使用。
---

# Agent 执行协议

先读[领域契约](../../../docs/specs/foundation/agent-runtime.md)。

1. 从 core/agent_protocol.py 和 agent/tasks/runtime.py 追踪真实调用。工具入参声明在 Pydantic 模型，说明前台只读、复用、审核和检查点语义。调用者只能提供业务输入，宿主签发作用域。
2. 对照 ToolWait、审批及任务送达路径。父级预算和撤权在执行、返回时均生效。拒绝用工具成功替代送达回执，避免任务正文、凭证进入协议投影。
3. 运行 `uv run --locked pytest tests/core/test_agent_protocol.py tests/agent/test_agent_tasks.py tests/agent/test_dynamic_subagents.py`，覆盖无效返回、父任务改口、提交中断、取消和重复结算。
