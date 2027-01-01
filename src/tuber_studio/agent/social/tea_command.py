"""Verified owner controls for the private board, shared across Studio Chat and linked channels."""

import re

from ...core.control_plane import ControlBatch, ControlOp
from ...core.plugins import PluginHealth, PluginMeta


class TeaOwnerCommand:
    meta = PluginMeta(
        id="teahouse_control",
        name="茶水间设置",
        domain="skill",
        capabilities=["owner_command"],
        description="号主可查看状态、只读、暂停、参与草拟、设置回访间隔与每日决策数。",
    )

    def __init__(self, runtime, controls):
        self.runtime = runtime
        self._controls = controls

    def health(self):
        return PluginHealth(plugin_id=self.meta.id, domain="skill", enabled=True, status="ready")

    @staticmethod
    def match_owner_command(text):
        s = text.strip().strip("。？！!?").strip()
        hit = re.fullmatch(r"(?:/?|请|帮我|把|将|请把|帮我把)?(?:工坊的?|我的)?茶水间[：:\s，,]*(.*)", s)
        if not hit:
            return None
        action = hit.group(1).strip()
        if action in {"", "状态", "什么状态", "查看状态", "现在什么状态", "怎么设置"}:
            return ("status", None)
        if action in {"暂停", "停用", "退出", "关闭", "先暂停", "先别去", "关掉"}:
            return ("mode", "off")
        if action in {
            "只看",
            "只读",
            "仅阅读",
            "静音",
            "改成只读",
            "改为只读",
            "改成仅阅读",
            "改为仅阅读",
            "只读不回",
        }:
            return ("mode", "read")
        if action in {"参与", "起草", "先审核", "先审后发", "回复先给我看", "改成先审后发", "开启逐条审核"}:
            return ("review", None)
        if action in {"免审", "自动回复", "免逐条审核", "开启自动发表"}:
            return ("grant", None)
        for field, pattern in (
            (
                "interval_minutes",
                r"(?:每|回访间隔(?:改为|设为)?|间隔)\s*(\d+)\s*分钟(?:看一次|回访一次|回访)?",
            ),
            ("daily_limit", r"(?:每天|每日)(?:最多|上限)?\s*(\d+)\s*(?:次|条)"),
        ):
            if m := re.fullmatch(pattern, action):
                return (field, int(m[1]))
        return None

    def current_receipt(self, reference):
        board = self.runtime.teahouse
        room, actor, _ = board.scope()
        prefix = f"tea-policy:{room}:{actor}:"
        if not isinstance(reference, str) or not reference.startswith(prefix):
            return None
        suffix = reference.removeprefix(prefix)
        if not suffix.isdecimal() or len(suffix) > 16:
            return None
        rev = int(suffix)
        row = board.store.one(
            "SELECT rev FROM tea_control_receipts WHERE room=? AND actor=? AND rev=?", (room, actor, rev)
        )
        if not row:
            return None
        current, policy = board.member()
        return {
            "resource": "teahouse_policy",
            "visibility": "local_private",
            "revision": rev,
            "status": "current" if rev == current else "superseded",
            "current": policy.model_dump(),
        }

    async def handle_owner_command(self, turn, selection, model):
        turn.verify()
        board = self.runtime.teahouse
        field, value = selection
        ref = ""
        if field == "grant":
            return {
                "reply_text": "免逐条审核会允许角色独立在本地板写入。请到「社交会话 → 茶水间」完成专用授权；当前设置未改。"
            }
        if field == "review":
            # Review is a narrowing of the mode; clear existing automatic permission before enabling draft work.
            field, value = "mode", "compose"
            if board.policy().auto_local:
                from .tea_models import TeaGrant

                board.grant(TeaGrant(scope_token=board.scope()[2], enabled=False))
        if field != "status":
            controls = self._controls()
            batch = ControlBatch(
                scope="persistent",
                ops=[ControlOp(domain="system", target=f"system.teahouse.{field}", value=value)],
            )
            preview = controls.preview(batch)
            batch.optimistic_scope_hash = preview.optimistic_scope_hash
            receipt = await controls.apply_t0(batch, request_id=turn.request_id, verify=turn.verify)
            if receipt.status not in ("applied", "noop"):
                return {"reply_text": "该次调整没有生效，请核对当前角色和授权。"}
            if receipt.status == "applied":
                room, actor, _ = board.scope()
                ref = f"tea-policy:{room}:{actor}:{board.member()[0]}"
        turn.verify()
        p = board.policy()
        mode = {"off": "暂停", "read": "只读", "compose": "可起草"}[p.mode]
        return {
            "reply_text": f"茶水间：{mode}，{'本地自动发表' if p.auto_local else '逐条审核'}；回访间隔 {p.interval_minutes} 分钟，每日最多 {p.daily_limit} 次决策。",
            "receipt_ref": ref,
        }
