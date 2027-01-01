"""Original pictures drawn for the signed-in Studio owner's current conversation."""
from __future__ import annotations

import json
import re

from fastapi import HTTPException

from ...core.drawing import DrawingScope
from ...core.models import content_hash
from ...core.plugins import PluginHealth, PluginMeta

TOOL = "create_image"


def _skill(runtime):
    hub = getattr(runtime, "plugins", None)
    return hub.get_registry("skill") if hub else None


def enabled(runtime):
    reg = _skill(runtime)
    return bool(reg and reg.is_enabled(TOOL))


def _profile(runtime):
    channels = runtime.plugins.get_registry("channel")
    if not channels or (channels.get("owner_chat") and not channels.is_enabled("owner_chat")):
        raise ValueError("私聊图片入口当前未启用")
    return channels.resolve_visual_profile("owner_chat")


def _scope(binding, owner, conversation, request_id):
    return DrawingScope(account_id=str(binding[0] or ("studio:" + owner)), character_id=binding[1],
                        channel="owner_chat", thread_id=content_hash([owner, *binding, conversation]),
                        source_id=str(request_id), private=True)


def local_tool_menu(runtime):
    try:
        return runtime.operation_images.creation.local_tools(_profile(runtime))
    except (ValueError,AttributeError):
        return {}


async def capability_menu(ctx,char,data,request_id):
    r=ctx.runtime
    if not enabled(r) or not data._owner_authorized or not data._owner_authorized() or data.temporary or data.call_scope or data.call_context:
        return {}
    try:
        profile=_profile(r)
    except ValueError:
        return {}
    scope=_scope(ctx.binding(char),ctx.private_owner,ctx.conversation(char),request_id)
    return await r.operation_images.creation.available_tools(scope,profile=profile)


class WorkbenchPictures:
    meta = PluginMeta(id=TOOL, name="私聊原创画", domain="skill",
                      capabilities=["owner_command", "direct_chat_only", "original_picture"],
                      description="按当前号主请求作画，在原会话交付 PNG；不发布、不入共享图库。")
    execution_timeout = None

    def __init__(self, runtime):
        self.runtime = runtime

    def health(self):
        return PluginHealth(plugin_id=TOOL, domain="skill", enabled=True, status="ready")

    @staticmethod
    def match_owner_command(text):
        # Ordinary requests are selected by the intent router. This shortcut also avoids the router
        # entirely on explicit requests and works when no separate routing model is configured.
        m = re.fullmatch(r"/(?:画|绘图|draw)\s+(.+)", text.strip(), flags=re.I | re.S)
        return m[1] if m else None

    def current_receipt(self, reference):
        return None

    async def handle_owner_command(self, turn, selection, model):
        del model
        if not turn.direct_chat:
            raise ValueError("只在已验证的工作台会话中作画")
        turn.verify()
        r = self.runtime
        reg = _skill(r)
        scope = _scope(turn.scope[:4], turn.scope[-2], turn.conversation, turn.request_id)
        profile = _profile(r)
        if not profile.allows_image("image/png", with_text=True):
            raise ValueError("当前工作台不允许交付图片")
        images = r.operation_images.creation
        request,call=selection if isinstance(selection,tuple) else (selection,None)
        result = await images.execute_call(r,scope,request,call,profile=profile,with_text=True,check=turn.verify)
        turn.verify()
        if result["status"] != "ready" or not result["artifact_id"]:
            return {"reply_text": "这次还没有可以打开的画。"}
        asset = images.read(scope, result["artifact_id"], profile=_profile(r), with_text=True)
        data = {"width": asset["width"], "height": asset["height"], "source_kind": asset["source_kind"]}
        if asset.get("plan_origin") == "procedural":
            data["plan_origin"] = "procedural"
        return {"reply_text": "画好了。", "card": {"type": "original_picture", "data": data},
                "picture_receipt": {"id": result["artifact_id"], "grant": reg.generation(TOOL)}}


def visible(ctx, saved):
    ref = saved.get("picture_receipt") or {}
    char = ctx.runtime.character
    reg = _skill(ctx.runtime)
    return bool(reg and reg.is_enabled(TOOL) and ref.get("grant") == reg.generation(TOOL)
                and saved.get("owner_source") == ctx.private_owner and saved.get("publication_scope") == ctx.binding(char)
                and saved.get("conversation_id") == ctx.conversation(char))


def read(ctx, request_id: str):
    saved = json.loads(ctx.current_turn(request_id, read_only=True)["result"])
    if (saved.get("card") or {}).get("type") != "original_picture" or not visible(ctx, saved):
        raise HTTPException(404, "当前会话没有这幅画")
    scope = _scope(saved["publication_scope"], ctx.private_owner, saved["conversation_id"], request_id)
    try:
        return ctx.runtime.operation_images.creation.read(scope, saved["picture_receipt"]["id"],
                                                          profile=_profile(ctx.runtime), with_text=True)
    except (ValueError, LookupError):
        raise HTTPException(404, "当前会话没有可读取的原图") from None


def clear(ctx, db, owner_turns, bindings):
    """Only erase artwork belonging to the exact private turns the owner is clearing."""
    for row in db.execute("SELECT request_id,result FROM operator_chat_turns WHERE " + owner_turns
                          + " AND json_type(result,'$.picture_receipt')='object'", bindings):
        saved = json.loads(row["result"])
        scope = _scope(saved["publication_scope"], ctx.private_owner, saved["conversation_id"], row["request_id"])
        ctx.runtime.operation_images.creation.discard(scope, saved["picture_receipt"]["id"], db=db)
