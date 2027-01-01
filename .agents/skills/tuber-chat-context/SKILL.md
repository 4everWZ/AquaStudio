---
name: tuber-chat-context
description: 修改单时间线、Reply、上下文预算、撤回或中断续接时使用。
---

# Chat 话题与上下文

先读[领域契约](../../../docs/specs/foundation/context-and-compaction.md)。

1. 沿 agent/chat/executions.py 的受理、回复锚点和原件授权到达 context 与 transport。保留身份和修订，按源重建，绝不把历史引用当作写授权。
2. 在 A 挂起、B 先完成时分别 Reply 两条消息。核对实际入模、任务、取消、刷新后重试和旧摘要失效，检查授权收紧时以最新事实为准。临时消息不得变为持久话题。
3. 运行 `uv run --locked pytest tests/agent/test_chat_execution_sessions.py tests/persona/test_window_lifecycle.py`，再用 tests/browser/chat_execution_acceptance.py 走实际浏览器。
