"""Project task transitions into the private conversation that started them."""

import json
from uuid import UUID, uuid5

from ...core.models import content_hash
from ...core.store import dump
from ..memory_organizer import recall as recall_memory
from ..tasks.delivery import waiting_delivery as waiting_delivery
from .lookup.dynamic_publication import PUBLICATION_TOOL, publication_progress


def delivery_turn_id(task, status, steps):
    step = steps[-1]["id"] if status in {"awaiting_approval", "waiting"} and steps else None
    event = f"chat:{task['revision']}:{status}:{step or ''}"
    if status == "waiting" and step:
        checkpoint = steps[-1].get("checkpoint") or {}
        items = checkpoint.get("items") or {}
        event += ":" + content_hash({
            "interaction": checkpoint.get("interaction"),
            "status": checkpoint.get("status"),
            "items": {key: (item.get("status"), item.get("number")) for key, item in items.items()}
            if isinstance(items, dict) else {},
        })
    return str(uuid5(UUID(task["id"]), event)), step


def event_chat_origin(task):
    plan = task.get("plan")
    grant = (plan.get("event_grant") or {}) if isinstance(plan, dict) else {}
    return task.get("event_chat_origin") or grant.get("chat_origin")


def record_chat_delivery(database, task, status, steps, created):
    watch_origin = event_chat_origin(task)
    origin_id = watch_origin["request_id"] if watch_origin else task["id"]
    origin = database.execute("SELECT * FROM operator_chat_turns WHERE request_id=?", (origin_id,)).fetchone()
    if not origin and not watch_origin and task.get("creative_goal_id"):
        origin_id = task["creative_goal_id"]
        origin = database.execute("SELECT * FROM operator_chat_turns WHERE request_id=?", (origin_id,)).fetchone()
    if not origin:
        return False
    saved = json.loads(origin["result"])
    account, character, version, _, owner, _ = task["scope"]
    if watch_origin:
        # Never fall back to an older goal thread when this grant turn is absent or cleared.
        if (saved.get("event_watch_origin") != {k: v for k, v in watch_origin.items() if k != "request_id"}
                or watch_origin["goal_id"] != task.get("creative_goal_id")
                or saved.get("execution_scope") != task["scope"] or not saved.get("conversation_id")):
            return False
        bound = origin_id
    else:
        bound = saved.get("task_origin")
        if bound is None:
            card = saved.get("card") or {}
            if card.get("type") == "agent_task":
                bound = card["data"]["id"]
    if (bound != origin_id
            or origin["character_id"] != character or origin["character_version"] != version
            or saved.get("owner_source") != owner or saved.get("account_id") != account):
        return False
    identity, step = delivery_turn_id(task, status, steps)
    delivery = {"task_id": task["id"], "revision": task["revision"], "status": status, "step_id": step}
    result = {"task_delivery": delivery, "account_id": account, "owner_source": owner,
              "conversation_id": saved.get("conversation_id"),
              "character_name": saved.get("character_name"), "memory_intent": "task_delivery"}
    if saved.get("topic") and origin["message"] and saved.get("reply_text"):
        # Link only an existing branch. Keep the task, receipt and final text in their own domains.
        result["topic_parent"] = {
            "message_id": "assistant:" + origin_id,
            "revision": content_hash([
                {"role": "user", "content": origin["message"]},
                {"role": "assistant", "content": saved["reply_text"]},
            ]),
        }
    if saved.get("call_origin"):
        result["call_origin"] = saved["call_origin"]
    inserted = database.execute(
        "INSERT OR IGNORE INTO operator_chat_turns VALUES (?,?,?,?,?,?)",
        (identity, character, version, "", dump(result), created),
    )
    return inserted.rowcount == 1


def project_task_delivery(ctx, row, result, delivery):
    """Read the task and its same-version receipt into the original private timeline."""
    turn = {
        "request_id": row["request_id"],
        "assistant_only": True,
        "assistant_message_id": "assistant:" + row["request_id"],
        "message": "",
        "created_at": row["created_at"],
        "task_delivery": delivery,
        **({"topic": result["topic"]} if result.get("topic") else {}),
        "character_name": result.get("character_name"),
    }
    task = ctx.runtime.tasks.current(delivery["task_id"])
    if (not task or result["account_id"] != ctx.account() or delivery["revision"] != task["revision"]
            or (result.get("conversation_id") and result["conversation_id"] != ctx.conversation(ctx.runtime.character))
            or delivery["status"] != task["status"]):
        return turn | {"hidden": True}
    steps = ctx.runtime.tasks._current_steps(task)
    if not steps and task["status"] == "cancelled":
        steps = task["steps"][-1:]
    if delivery["step_id"] and (not steps or steps[-1]["id"] != delivery["step_id"]):
        return turn | {"hidden": True}
    view = ctx.runtime.tasks.view(task)
    approval = steps[-1].get("approval") if view["status"] == "awaiting_approval" and steps else None
    if approval and not any(step.get("id") == delivery["step_id"] for step in view["steps"]):
        approval = None
    action = steps[-1] if steps and steps[-1]["tool"] == PUBLICATION_TOOL and ctx.runtime.tasks.can_control(task) else {}
    checkpoint = action.get("checkpoint") or {}
    items = (action.get("result") or {}).get("items")
    pending_items = checkpoint.get("items")
    if items is None and pending_items:
        items = list(pending_items.values())
    interaction = checkpoint.get("interaction")
    if delivery["status"] == "waiting" and (
        not waiting_delivery(steps) or delivery_turn_id(task, "waiting", steps)[0] != row["request_id"]
    ):
        return turn | {"hidden": True}
    reply = result.get("reply_text") or view["message"]
    if action and approval:
        reply = "核对这批待发动态后，勾选要公开发布的草稿。"
    elif items is not None and delivery["status"] != "waiting":
        reply = publication_progress(items, len(items))
    if items is not None:
        items = [{key: value for key, value in item.items() if key != "write_token"} for item in items]
    artifact = ctx.runtime.tasks.workspace.latest(task["id"]) if delivery["status"] == "completed" else None
    artifact_link = None
    if (artifact and artifact["task_revision"] == delivery["revision"]
            and ctx.runtime.tasks.edition_recallable(task["id"], artifact["task_revision"], historical=True)):
        artifact_link = (
            f"/api/v1/agent/tasks/{task['id']}/artifacts/"
            f"{artifact['task_revision']}/{artifact['edition']}?download=true"
        )
    sources = recall_memory.delivery_citations(view["steps"], (task["plan"] or {}).get("selected", {}))
    return turn | {
        "reply_text": reply,
        "reply_format": "markdown",
        **({"sources": sources} if sources else {}),
        "card": {"type": "task_delivery", "data": {
            "id": task["id"],
            "status": view["status"],
            "approval": approval,
            "revision": task["revision"],
            "step_id": delivery["step_id"],
            "can_control": ctx.runtime.tasks.can_control(task),
            "items": items,
            "interaction": interaction,
            "artifact_download": artifact_link,
            "title": task["goal"] if (task["creative_goal_id"] and task["creative_goal_id"] != task["id"]) else None,
        }},
    }
