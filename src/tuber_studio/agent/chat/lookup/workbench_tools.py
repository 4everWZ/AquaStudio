"""Owner-chat capability directory backed dynamically by ControlRegistry."""

from __future__ import annotations

from ...control import ControlRegistry

_DOMAIN_LABELS: dict[str, str] = {
    "live": "直播与演出",
    "operations": "自主运营与渠道",
    "persona": "角色、宠物与记忆",
    "system": "系统状态与受限设置",
}

_BACKGROUND_TOOL_NAMES: tuple[str, ...] = (
    "operation_status",
    "today_activity",
    "web_search",
    "web_page",
    "inspect_video",
    "delegate_text",
    "live_status",
    "live_handoff",
    "game_status",
    "game_action",
    "plan_video_script", "generate_remotion_project", "render_remotion_video", "video_workspace",
)


def capabilities(runtime, *, registry: ControlRegistry | None = None):
    """Build the owner-facing capability directory dynamically from ControlRegistry and TaskRuntime."""
    reg = registry or ControlRegistry.for_runtime(runtime)
    lines = ["我可以当场查看或调整这些控制域："]
    for domain in reg.domains():
        label = _DOMAIN_LABELS.get(domain, domain)
        specs = reg.catalog([domain])
        if not specs:
            continue
        direct_titles = [spec.title for spec in specs if spec.risk_tier != "T2"]
        t2_titles = [spec.title for spec in specs if spec.risk_tier == "T2"]
        if direct_titles:
            lines.append(f"- {label}：{'、'.join(direct_titles)}。")
        if t2_titles:
            lines.append(f"- {label}（受保护项，需在设置页手动操作）：{'、'.join(t2_titles)}。")

    resources = getattr(runtime, "resources", None)
    if resources is not None:
        available, unavailable = resources.chat_availability()
        if available:
            lines.append("- 可在 Chat 中设计、预览并确认的资源：" + "、".join(item.title for item in available) + "。")
        if unavailable:
            lines.append("- 当前 Chat 编辑不可用：" + "、".join(unavailable) + "。")

    lines.append(
        "我也能查运营活动、视频进度、直播与游戏状态及回执；还能按时长或时间段开启、查看和取消定时自主运营。"
    )
    tasks = getattr(runtime, "tasks", None)
    tools_map = getattr(tasks, "tools", None) or {}
    background = [tools_map[name] for name in _BACKGROUND_TOOL_NAMES if name in tools_map]
    if background:
        lines.append("需要持续推进时，可以交办给后台。当前后台工具有：")
        lines.extend(f"- {tool.description}" for tool in background)
    if "video_workspace" in tools_map and getattr(runtime, "remotion_skill", None):
        video = runtime.remotion_skill.workspace_capabilities()
        if video["motion_graph"]:
            lines.append("- 视频创作支持自由多层动效、独立相机/关键帧、公开素材、实际节拍与分轨，可修改已有工程并导出完整可编辑 ZIP。剪映草稿由用户本地工具生成，尚不表示已在剪映打开。")
        lines.append("- 视频渲染环境当前" + ("就绪。" if video["render_ready"] else "尚未就绪，可以策划和编辑脚本。"))
    return {"reply_text": "\n".join(lines), "reply_format": "markdown", "card": None}
