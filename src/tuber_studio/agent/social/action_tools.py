"""Named social actions with source-bound original creation parameters.

The existing single-action Responses adapter chooses exactly one action.
No text is discarded or converted into an image submission.
"""
from __future__ import annotations

from ...core.drawing import CreativeCall, creative_call_schema
from ...core.models import InteractionSignals
from ...operations.facade import selected_action, single_action_request
from ...persona.memory.association import RecallRequest
from .models import Decision


def social_tools(payload):
    enabled = set(payload.get("interaction", {}).get("available_actions", ()))
    common = {
        "signals": InteractionSignals.model_json_schema(),
        "reason": {"type": "string", "maxLength": 300},
    }
    text = {"type": "string", "minLength": 1, "maxLength": 4000}
    meme_id = Decision.model_json_schema()["properties"]["meme_id"]
    curation = Decision.model_json_schema()["properties"]["curation"]
    tools = []
    def add(name, description, props, required=()):
        tools.append({"type":"function", "name":name, "description":description, "strict":True,
                      "parameters":{"type":"object","additionalProperties":False,
                                    "properties":props,"required":list(required)}})
    if "reply" in enabled:
        add("reply","文字回复、问题解答或自然接住分享；不是画图请求。",common | {"text":text},("text",))
    if "meme" in enabled:
        add("meme","只发一个符合当前语义且可独立表达的已有表情。",common | {"meme_id":meme_id,"curation":curation},("meme_id",))
    if "reply_meme" in enabled:
        add("reply_meme","文字与一个语义相符的已有表情。",common | {"meme_id":meme_id,"text":text,"curation":curation},("text","meme_id"))
    for action in ("silence","like","dislike"):
        if action in enabled:
            desc={"silence":"自然收尾或不应介入。","like":"对具体内容独立认可。","dislike":"反对有具体证据的错误。"}[action]
            add(action,desc,common)
    if "create_image" in enabled:
        for name,description in payload.get("creative_tools",{}).items():
            props=creative_call_schema({name:description})["properties"]
            args={key:props[key] for key in ("variant","kind")}
            required=["request_quote"]
            if name=="draw_canvas":
                args["composition"] = props["composition"]
                required.append("composition")
            elif name=="generate_illustration":
                args.update(prompt=props["prompt"], composition=props["composition"])
                required.append("prompt")
            args["request_quote"]={"type":"string","minLength":2,"maxLength":300,
                "description":"连续逐字引用当前来信明确要求你原创并交付图片的原话。不是背景描述、技术提问、分享或想法。"}
            if payload.get("visual_delivery",{}).get("image_with_text"):
                args["text"]=text
            add(name,"仅当前对象明确请你创作一幅新图并交付时可调用。"+description,
                common | args,required)
    if payload.get("may_recall_public_memory"):
        add("recall_public_memory","按当前线索查一件获准公开记忆，最多一次。",
            {"query":{"type":"string","minLength":2,"maxLength":120}},("query",))
    return tools


def decode_social_action(turn, tools):
    turn=selected_action(turn,tools)
    if len(turn.calls)!=1 or getattr(turn,"text","").strip():
        raise ValueError("社交动作必须为一个完整工具调用，未提交")
    call = turn.calls[0]
    args = dict(call.arguments)
    name = call.name
    definition=next(tool["parameters"] for tool in tools if tool["name"]==name)
    if set(args)-set(definition["properties"]) or set(definition["required"])-set(args):
        raise ValueError("动作参数与本轮工具能力不符，未提交")
    if name=="recall_public_memory":
        return RecallRequest(action=name,**args)
    if name in {"draw_canvas","generate_illustration","draw_strokes"}:
        quote=args.pop("request_quote")
        text=args.pop("text","")
        signals=args.pop("signals",{})
        reason=args.pop("reason","")
        creative=CreativeCall(tool=name,**args)
        return Decision(action="create_image", creative_call=creative,request_quote=quote,
                        creative_delivery="required_text" if text else "requested_image_only",
                        text=text,signals=signals,reason=reason)
    return Decision(action=name,**args)


def social_action_wire(items,tools):
    return single_action_request(items,tools)
