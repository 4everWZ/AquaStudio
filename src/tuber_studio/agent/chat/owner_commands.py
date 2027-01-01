"""Dispatch opt-in interactive skills from a server-verified owner turn."""

from __future__ import annotations

from fastapi import HTTPException

from ...core.skill_plugins import OwnerTurn, execute_command, matching_commands
from ..control.service import ControlService
from .control_cards import _confirmation_card_data


def _registry(ctx):
    hub = getattr(ctx.runtime, "plugins", None)
    return hub.get_registry("skill") if hub else None


async def owner_command(ctx, data, request_id, char, account, pending, model, *, routed_picture=False, creative_call=None):
    registry = _registry(ctx)
    if (not registry or data._owner_authorized is None
            or data.intent is not None and (not routed_picture or data.intent.action != "create_image")
            or data.temporary or data.call_scope
            or data.call_context or data.window
            or data.video_selection or data.opened_artifact or data.creative_goal_id):
        return None
    if not data._owner_authorized():
        raise HTTPException(403, "号主授权已撤回。")
    if routed_picture:
        skill = registry.get("create_image")
        if not skill or not registry.is_enabled("create_image") or "original_picture" not in skill.meta.capabilities:
            return None
        matches = [(skill, (data.message,creative_call))]
    else:
        matches = await matching_commands(registry, data.message, direct_chat=True)
    if not matches:
        return None
    if len(matches) != 1:
        return {"reply_text": "这句话对应多个操作，请单独指定一件事。", "card": None}
    skill, selection = matches[0]
    identity = ctx.runtime.tasks.identity
    scope = tuple(identity())
    binding = ctx.binding(char)
    generation = registry.generation(skill.meta.id)

    def verify():
        if (not data._owner_authorized() or scope[:4] != tuple(binding) or scope[-2] != ctx.private_owner
                or not identity.grant_current(scope) or ctx.account() != account
                or pending.stopped or ctx.conversation(char) != pending.conversation
                or not registry.is_enabled(skill.meta.id) or registry.get(skill.meta.id) is not skill
                or registry.generation(skill.meta.id) != generation):
            raise ValueError("号主、账号、角色、会话或能力授权已变化")

    turn = OwnerTurn(request_id, data.message, pending.conversation, scope, verify, direct_chat=True)

    result = await execute_command(registry, skill, turn, selection, model)
    if not result.ok:
        raise HTTPException(503, "本次操作未完整结束，请在原会话核对记录。")
    ctx.check_scope(char, account)
    if ctx.conversation(char) != pending.conversation:
        raise HTTPException(409, "对话已切换，请在运营记录核对结果。")
    response = result.result
    revision_receipt = "revision_receipt" in skill.meta.capabilities
    original_picture = (skill.meta.id == "create_image" and "original_picture" in skill.meta.capabilities
                        and (response.get("card") or {}).get("type") == "original_picture" and response.get("picture_receipt"))
    response["card"] = response.get("card") if revision_receipt or original_picture else None
    proposal = response.pop("control_proposal", None)
    if proposal is not None and "control_proposal" in skill.meta.capabilities:
        verify()
        preview = await ControlService.for_runtime(ctx.runtime).stage(request_id, proposal)
        verify()
        response["binding"] = ctx.control_binding(char)
        response["card"] = {
            "type": "control_confirmation", "data": _confirmation_card_data(preview, request_id=request_id)
        }
    if not original_picture:
        response.pop("picture_receipt", None)
    response |= {"owner_source": ctx.private_owner, "publication_scope": binding, "assistant_context": False}
    if ref := response.pop("receipt_ref", None):
        receipt = {"skill": skill.meta.id, "reference": ref}
        if revision_receipt:
            # A successful edit invalidates the original action grant. Only a fresh,
            # read-only receipt may cross edits within the same owner/account/version.
            receipt["read_scope"] = response.pop("publication_scope")[:3]
        response["owner_command_receipt"] = receipt
    return response


def refresh_owner_receipt(ctx, result):
    if result.get("picture_receipt"):
        from .pictures import visible as picture_visible
        return result if picture_visible(ctx, result) else {"reply_text": "这幅画当前不可查看。", "card": None}
    if not (ref := result.get("owner_command_receipt")):
        return result
    scope = ref.get("read_scope")
    if scope is not None and (
        result.get("owner_source") != ctx.private_owner or scope != ctx.binding(ctx.runtime.character)[:3]
    ):
        return {"reply_text": "请切回当时的账号和角色查看回执。", "card": None}
    registry = _registry(ctx)
    plugin_id = ref["skill"]
    if registry and registry.is_enabled(plugin_id) and (skill := registry.get(plugin_id)):
        fresh = registry.run_isolated(plugin_id, skill.current_receipt, ref["reference"], timeout_seconds=None)
        if fresh.ok and fresh.result:
            return result | fresh.result
    if scope is not None:
        return {"reply_text": "当前无法核验这次操作，请到工作台查看记录。", "card": None}
    return result
