"""Explicit owner requests over the existing plugin control catalog."""

from __future__ import annotations

import json
import re

from ...core.control_plane import ControlBatch, ControlOp
from ...core.plugins import PluginHealth, PluginMeta
from .service import ControlService

_USAGE = "可用 /插件 查看领域，/插件 领域 查看清单，/插件 领域.标识 查看详情。启停请用 /插件 启用 领域.标识 或 /插件 停用 领域.标识。"


class PluginCommand:
    meta = PluginMeta(
        id="plugin_management", domain="skill", name="插件管理",
        description="查询插件，按权限切换或提交公开配置。",
        capabilities=["owner_command", "control_proposal"],
    )

    def __init__(self, runtime):
        self.runtime = runtime

    def health(self):
        return PluginHealth(plugin_id=self.meta.id, domain="skill", enabled=True, status="ready")

    @staticmethod
    def match_owner_command(text):
        match = re.fullmatch(r"/插件(?:[ \t]+([^\r\n]+))?", text.strip())
        return match[1] or "" if match else None

    def current_receipt(self, reference):
        return None

    def describe(self, key, *, direct):
        controls = ControlService.for_runtime(self.runtime)
        summary = controls.registry.provider("system").read_value(self.runtime, "system.plugins")
        if not key:
            return "已安装 " + str(len(summary["plugins"])) + " 个插件。领域有 " + "、".join(summary["domains"]) + "。\n" + _USAGE
        lines = []
        states = {(s["domain"], s["plugin_id"]): s for s in summary["states"]}
        health = {(s["domain"], s["plugin_id"]): s for s in summary["health"]}
        for meta in summary["plugins"]:
            domain, name = meta["domain"], meta["id"]
            if key not in (domain, f"{domain}.{name}"):
                continue
            state = states[domain, name]
            report = health.get((domain, name), {})
            status = state["blocked_by"] or "生效中"
            if state["effective"] and report.get("status") in {"degraded", "error"}:
                status = "运行异常"
                if direct and report.get("reason"):
                    status += " · " + report["reason"]
            lines.append(f"{meta['name']}（{domain}.{name}）{status}")
            if direct and "." in key and state["config"]:
                lines.append("配置 " + json.dumps(state["config"], ensure_ascii=False))
        return "\n".join(lines) or _USAGE

    async def handle_owner_command(self, turn, selection, model):
        turn.verify()
        parts = selection.split(maxsplit=2)
        if len(parts) < 2:
            return {"reply_text": self.describe(selection, direct=turn.direct_chat)}
        verb, key = parts[:2]
        domain, _, name = key.partition(".")
        value = {"domain": domain, "plugin_id": name}
        controls = ControlService.for_runtime(self.runtime)
        if key == self.meta.key:
            return {"reply_text": "请在工作台管理这个命令本身。"}
        try:
            if verb in ("启用", "停用") and len(parts) == 2:
                value["enabled"] = verb == "启用"
            elif verb == "配置" and turn.direct_chat and len(parts) == 3:
                value["config"] = json.loads(parts[2])
            else:
                return {"reply_text": _USAGE}
            operation = ControlOp(domain="system", target="system.plugin_toggle", value=value)
            batch = ControlBatch(scope="persistent", ops=[operation])
            preview = controls.preview(batch)
            batch.optimistic_scope_hash = preview.optimistic_scope_hash
            if preview.max_risk_tier == "T1" and turn.direct_chat:
                return {"reply_text": "请核对插件及受影响的授权，确认后执行。", "control_proposal": batch}
            if preview.max_risk_tier != "T0" or preview.blocked_t2_ops:
                return {"reply_text": "此项须在工作台核对，当前未修改。"}
            receipt = await controls.apply_t0(batch, request_id=turn.request_id, verify=turn.verify)
            if receipt.status != "applied":
                return {"reply_text": "插件状态未更新，请在工作台核对。"}
        except (ValueError, PermissionError):
            return {"reply_text": "未通过插件权限、配置或状态校验，请在工作台核对。"}
        turn.verify()
        return {"reply_text": self.describe(key, direct=turn.direct_chat)}
