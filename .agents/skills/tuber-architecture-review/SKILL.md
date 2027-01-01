---
name: tuber-architecture-review
description: 复核领域归属、公共契约、插件移除、架构与 CI 守卫时使用。
---

# 分层与扩展复核

先读[领域契约](../../../docs/specs/foundation/architecture.md)。

1. 标出状态、授权与回执的唯一所有者。从 app/plugin_wiring.py 和对应工作台沿同一能力检查调用者，区分运行时能力与静态声明。
2. 逐项验证单插件故障、替换、停用、撤权与重启。移除试验在隔离副本中只排除目标包，保留宿主业务状态和历史，检查 API 启动、前端构建及本地功能。
3. 运行 `uv run --locked pytest tests/architecture tests/app/test_plugin_routes.py` 和 `pnpm --dir frontend run lint`。核对运行结果、权威文档与回放，不能为失败增加宽泛豁免。
