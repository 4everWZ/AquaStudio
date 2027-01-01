"""Persist owner message execution state in the existing conversation timeline."""

import json
import time

from fastapi import HTTPException

from ...core.models import content_hash
from ...core.store import dump
from ...persona.memory.activity_gaps import workbench_life_binding
from ...persona.memory.life_facts import WORKBENCH_LATE_CHAT_FIELD, life_consent
from ..tasks.history import history_preference
from .lookup.personal_agent import object_scope


def submission(data):
    return data.model_dump(mode="json", exclude={"request_id", "message", "temporary", "window"})


def _read_anchor(ctx, message_id, conversation):
    """Resolve exactly the selected user/assistant bubble, within current owner scope."""
    if not message_id:
        return None
    if not history_preference(ctx.runtime)["history_enabled"]:
        raise HTTPException(409, "请先开启对话历史引用。")
    assistant = message_id.startswith("assistant:")
    identity = message_id.removeprefix("assistant:")
    row = ctx.current_turn(identity, read_only=True)
    saved = json.loads(row["result"])
    char = ctx.runtime.character
    if (saved.get("conversation_id", char["id"]) != conversation or saved.get("account_id", ctx.account()) != ctx.account()
            or row["character_version"] != char["version"] or saved.get("call_origin")
            or saved.get("owner_source", ctx.private_owner) != ctx.private_owner):
        raise HTTPException(404, "找不到当前私聊中的这条引用。")
    if not ctx.recall_visible(saved) or not ctx.runtime.daily_memory.history_turn_available(
        (ctx.account(), char["id"], char["version"]), "turn:" + identity, ctx.private_owner,
    ):
        raise HTTPException(409, "这条记录当前不可引用。")
    try:
        ctx.runtime.validate_memory_delivery(saved.get("organized_memory"), historical=True)
    except ValueError as error:
        raise HTTPException(409, "这条记录当前不可引用。") from error
    if saved.get("assistant_read_scope") not in (None, object_scope(ctx.runtime)):
        raise HTTPException(409, "引用来源授权已变化。")
    if assistant and (delivery := saved.get("task_delivery")) and delivery.get("status") == "completed":
        if not ctx.runtime.tasks.edition_recallable(delivery["task_id"], delivery["revision"]):
            raise HTTPException(409, "这项成果的引用来源已失效，可以查看历史，但不能继续引用。")
    visible = ctx.visible_turn(row, project_reply=False)
    if (visible.get("hidden") or (assistant and (
            not visible.get("reply_text") or saved.get("execution", {}).get("status", "completed") != "completed"))
            or (not assistant and not row["message"])):
        raise HTTPException(409, "这条消息还没有可以引用的内容。")
    # Keep the selected quote and its immediate dialogue pair, never the old execution transcript.
    messages = []
    if row["message"]:
        messages.append({"role": "user", "content": row["message"]})
    if assistant and visible.get("reply_text"):
        messages.append({"role": "assistant", "content": visible["reply_text"]})
    return {
        "message_id": message_id, "request_id": identity, "role": "assistant" if assistant else "user",
        "messages": messages, "text": visible["reply_text"] if assistant else row["message"],
        "source_topic": saved.get("topic") if assistant else None,
    }, parent_binding(saved) if assistant else None


def parent_binding(saved):
    return saved.get("reply_anchor") or saved.get("topic_parent")


def anchor_binding(anchor):
    if not anchor:
        return None
    # The original remains in its own domain; persist only the actual selected edition.
    return {"message_id": anchor["message_id"], "revision": content_hash(anchor["messages"])}


def reply_anchor(ctx, message_id, conversation):
    if not message_id:
        return None
    selected, parent = _read_anchor(ctx, message_id, conversation)
    # A reply can itself depend on an older reply. A withdrawn ancestor invalidates the derived
    # text, not the user's own input. Never expose the old execution transcript while checking.
    path = [selected]
    visited = {selected["request_id"]}
    while parent:
        current, upstream = _read_anchor(ctx, parent["message_id"], conversation)
        if anchor_binding(current) != parent or current["request_id"] in visited:
            raise HTTPException(409, "引用内容或授权已经变化，请重新选择引用。")
        visited.add(current["request_id"])
        path.append(current)
        parent = upstream
    path.reverse()
    if selected["source_topic"] and (len(path) == 1 or selected["source_topic"] != topic_projection(path[:-1])):
        raise HTTPException(409, "引用路径已经变化，请重新选择引用。")
    # An ancestry path is a read projection, never a copy of branch bodies in SQLite.
    return selected | {
        "history": [message for node in path for message in node["messages"]],
        "topic": topic_projection(path),
        "path": path,
    }


def topic_projection(path):
    return {"id": path[0]["request_id"], "depth": len(path),
            "revision": content_hash([anchor_binding(node) for node in path])}


def checked_parent(ctx, saved, result, conversation):
    current = reply_anchor(ctx, saved["message_id"], conversation)
    if saved != anchor_binding(current) or result.get("topic", current["topic"]) != current["topic"]:
        raise HTTPException(409, "引用内容或授权已经变化，请重新选择引用。")
    return current


def anchor_available(ctx, saved):
    anchor = parent_binding(saved)
    if not anchor:
        return True
    try:
        checked_parent(ctx, anchor, saved, ctx.conversation(ctx.runtime.character))
        return True
    except HTTPException:
        return False


def retry_submission(ctx, row, result):
    """Project the original user inputs only for an eligible failed execution."""
    char = ctx.runtime.character
    execution = result.get("execution") or {}
    if (execution.get("status") != "failed" or not execution.get("retryable")
            or result.get("owner_source") != ctx.private_owner or result.get("account_id") != ctx.account()
            or (row["character_id"], row["character_version"]) != (char["id"], char["version"])
            or result.get("conversation_id") != ctx.conversation(char) or result.get("call_origin")):
        return None
    inputs = result.get("submission")
    # Only these fields originated in the user's ChatTurn; never return a call token, tool transcript or receipt.
    if not isinstance(inputs, dict) or set(inputs) - {
        "reply_to_message_id", "video_selection", "intent", "opened_artifact", "creative_goal_id",
    }:
        return None
    anchor = result.get("reply_anchor") or {}
    if inputs.get("reply_to_message_id") != anchor.get("message_id") or anchor.get("unavailable"):
        return None
    from .models import ChatTurn
    try:
        data = ChatTurn.model_validate({"request_id": row["request_id"], "message": row["message"], **inputs})
    except ValueError:
        return None
    if submission(data) != inputs:
        return None
    if opened := data.opened_artifact:
        identity = str(opened.task_id)
        if (not ctx.task_history.read(identity, opened.model_dump(exclude={"task_id"}))
                or (data.creative_goal_id and (ctx.runtime.tasks.current(identity) or {}).get("creative_goal_id") != str(data.creative_goal_id))):
            return None
    return inputs


class ChatExecutions:
    def __init__(self, context):
        self.ctx = context
        # A process restart interrupts non-persisted computation, not the accepted user message.
        # Safe retries reuse the same identity; interrupted mutation dispatch is never replayed automatically.
        for row in context.store.all(
            "SELECT request_id,result FROM operator_chat_executions WHERE json_extract(result,'$.execution.status') IN ('queued','running','dispatching')"
        ):
            saved = json.loads(row["result"])
            status = saved["execution"]["status"]
            saved["execution"] |= {"status": "failed", "retryable": status != "dispatching"}
            saved["reply_text"] = "本次执行已中断，可以重新尝试。" if status != "dispatching" else "执行中断，请先核查操作结果。"
            context.store.execute("UPDATE operator_chat_executions SET result=? WHERE request_id=?", (dump(saved), row["request_id"]))

    def admit(self, data, call_origin, char, conversation):
        ctx = self.ctx
        request_id = str(data.request_id)
        row = ctx.turn(request_id)
        inputs = submission(data)
        if data.temporary or call_origin:
            return None, False
        if row:
            saved = json.loads(row["result"])
            execution = saved.get("execution")
            if not execution:
                return None, False  # Existing completed legacy turns use the established replay path.
            if (row["message"] != data.message or saved.get("submission") != inputs
                    or saved.get("owner_source") != ctx.private_owner or saved.get("account_id") != ctx.account()
                    or row["character_id"] != char["id"] or row["character_version"] != char["version"]
                    or saved.get("conversation_id") != conversation):
                raise HTTPException(409, "该请求已绑定其他消息。")
            if request_id in ctx.pending or execution["status"] != "failed" or not execution.get("retryable"):
                return ctx.visible_turn(row), False
            self.current_anchor(request_id, conversation)
            self.mark(request_id, "queued", clear_reply=True)
            return None, True
        if ctx.store.one("SELECT 1 FROM operator_chat_cleared_requests WHERE request_id=?", (request_id,)):
            raise HTTPException(409, "这段对话已清空，请重新发送消息。")
        anchor = reply_anchor(ctx, data.reply_to_message_id, conversation)
        saved = {"account_id": ctx.account(), "owner_source": ctx.private_owner, "conversation_id": conversation,
                 "character_name": ctx.store.display_name(char["id"]), "submission": inputs,
                 "execution": {"status": "queued", "execution_id": request_id}, "reply_text": "", "card": None}
        if anchor:
            saved["reply_anchor"] = anchor_binding(anchor)
            saved["topic"] = anchor["topic"]
        ctx.store.execute("INSERT INTO operator_chat_executions VALUES(?,?,?,?,?,?)",
                          (request_id, char["id"], char["version"], data.message, dump(saved), time.time()))
        return None, True

    def mark(self, request_id, status, *, message=None, retryable=None, clear_reply=False):
        row = self.ctx.turn(request_id)
        if not row:
            return
        saved = json.loads(row["result"])
        execution = saved.get("execution")
        if not execution or execution["status"] == "completed":
            return
        prior_status = execution["status"]
        execution["status"] = status
        if retryable is not None:
            execution["retryable"] = retryable and prior_status != "dispatching"
        if clear_reply:
            execution.pop("retryable", None)
            saved["reply_text"] = ""
        if message is not None:
            saved["reply_text"] = message
        self.ctx.store.execute("UPDATE operator_chat_executions SET result=? WHERE request_id=?", (dump(saved), request_id))

    def complete(self, database, result, request_id, char, message):
        row = database.execute("SELECT * FROM operator_chat_executions WHERE request_id=?", (request_id,)).fetchone()
        if not row:
            if database.execute("SELECT 1 FROM operator_chat_cleared_requests WHERE request_id=?", (request_id,)).fetchone():
                raise HTTPException(409, "会话已清空，请重新发送")
            database.execute("INSERT INTO operator_chat_turns VALUES(?,?,?,?,?,?)",
                             (request_id, char["id"], char["version"], message, dump(result), time.time()))
            return
        record = json.loads(row["result"])
        if not record.get("execution"):
            raise HTTPException(409, "这条消息已有结果。")
        if record["conversation_id"] != self.ctx.conversation(char):
            raise HTTPException(409, "会话已切换，请重新发送")
        result["execution"] = {"status": "completed", "execution_id": request_id}
        result.setdefault("owner_source", record["owner_source"])
        consent = life_consent(self.ctx.store, char, result.get("account_id"),
                               field=WORKBENCH_LATE_CHAT_FIELD, owner=self.ctx.private_owner)
        # Completion, not the admission timestamp; a returned, ordinary private
        # answer is the source. Tool/task/call/assistant-only outputs are not chat.
        if (consent.get("enabled") and row["created_at"] >= consent["enabled_at"]
                and result.get("memory_intent") == "chat" and result.get("private")
                and result.get("owner_source") == self.ctx.private_owner
                and message.strip() and str(result.get("reply_text") or "").strip()
                and not any(result.get(field) for field in (
                    "task_origin", "task_reference", "assistant_only", "call_origin", "card",
                    "tool_receipt", "owner_command_receipt", "picture_receipt", "clarification_request",
                )) and (binding := workbench_life_binding(self.ctx.runtime, char, result["account_id"]))):
            result["workbench_life_reply"] = {"binding": binding, "completed_at": time.time()}
        for key in ("reply_anchor", "topic_parent", "topic"):
            if key in record:
                result[key] = record[key]
        database.execute(
            "INSERT INTO operator_chat_turns VALUES(?,?,?,?,?,?)",
            (request_id, char["id"], char["version"], message, dump(result), row["created_at"]),
        )
        database.execute("DELETE FROM operator_chat_executions WHERE request_id=?", (request_id,))

    def history_sources(self, request_id, selected=None):
        row = self.ctx.turn(request_id)
        if not row:
            return None
        record = json.loads(row["result"])
        execution = record.get("execution") or {}
        if "history_source_ids" in execution:
            return execution["history_source_ids"]
        if selected is not None and execution.get("status") in {"queued", "running"}:
            execution["history_source_ids"] = list(selected)
            self.ctx.store.execute("UPDATE operator_chat_executions SET result=? WHERE request_id=?", (dump(record), request_id))
        return selected

    def current_anchor(self, request_id, conversation):
        row = self.ctx.turn(request_id)
        if not row:
            return None
        result = json.loads(row["result"])
        saved = parent_binding(result)
        if not saved:
            return None
        return checked_parent(self.ctx, saved, result, conversation)

    def select_topic(self, request_id, conversation, history, quote):
        """Resolve an optional router hint only against already authorized dialogue pairs."""
        if not (quote := quote.strip()):
            return None
        candidates = [
            item["_source_id"].removeprefix("turn:") for item in history
            if item.get("role") == "user" and item.get("_source_id") and quote in item["content"]
        ]
        if len(candidates) != 1:
            return None
        try:
            selected = reply_anchor(self.ctx, "assistant:" + candidates[0], conversation)
        except HTTPException:
            return None
        row = self.ctx.turn(request_id)
        if not row:
            raise HTTPException(409, "会话已变更，请重新发送")
        result = json.loads(row["result"])
        result.update(topic_parent=anchor_binding(selected), topic=selected["topic"])
        self.ctx.store.execute("UPDATE operator_chat_executions SET result=? WHERE request_id=?", (dump(result), request_id))
        return selected

    def topic_path(self, request_id):
        ctx = self.ctx
        conversation = ctx.conversation(ctx.runtime.character)
        selected = reply_anchor(ctx, "assistant:" + request_id, conversation)
        return {
            "conversation_id": conversation,
            "topic": topic_projection(selected["path"][:-1] or selected["path"]),
            "messages": [
                {"message_id": ("assistant:" if item["role"] == "assistant" else "") + node["request_id"],
                 "text": item["content"], "role": item["role"]}
                for node in selected["path"] for item in node["messages"]
            ],
        }

    def sessions(self, limit: int = 20) -> dict:
        ctx = self.ctx
        char = ctx.runtime.character
        active_id = str(ctx.conversation(char) or char["id"])
        account_id = ctx.account()
        scope = (char["id"], ctx.private_owner, char["version"], account_id, ctx.private_owner)
        rows = ctx.store.all(
            "SELECT request_id, message, result, created_at FROM (SELECT * FROM operator_chat_turns UNION ALL SELECT * FROM operator_chat_executions) WHERE character_id=? AND "
            "COALESCE(json_extract(result,'$.owner_source')=?,1) AND "
            "((character_version=? AND COALESCE(json_extract(result,'$.account_id'),'')=?) "
            "OR json_extract(result,'$.private_owner')=?) "
            "ORDER BY created_at DESC, request_id DESC",
            scope,
        )
        grouped: dict[str, dict] = {}
        for row in rows:
            try:
                saved = json.loads(row.get("result") or "{}")
            except ValueError:
                saved = {}
            conv_id = str(saved.get("conversation_id") or char["id"])
            created_at = float(row.get("created_at") or 0.0)
            entry = grouped.get(conv_id)
            if entry is None:
                grouped[conv_id] = {
                    "conversation_id": conv_id,
                    "character_id": char["id"],
                    "account_id": account_id,
                    "active": conv_id == active_id,
                    "turn_count": 1,
                    "last_request_id": row["request_id"],
                    "last_message": str(row.get("message") or "")[:120],
                    "started_at": created_at,
                    "updated_at": created_at,
                }
            else:
                entry["turn_count"] += 1
                if created_at < entry["started_at"]:
                    entry["started_at"] = created_at
        if active_id not in grouped:
            grouped[active_id] = {
                "conversation_id": active_id,
                "character_id": char["id"],
                "account_id": account_id,
                "active": True,
                "turn_count": 0,
                "last_request_id": None,
                "last_message": "",
                "started_at": None,
                "updated_at": None,
            }
        ordered = sorted(
            grouped.values(),
            key=lambda item: (item["active"], float(item["updated_at"] or 0.0)),
            reverse=True,
        )[: max(1, min(int(limit), 100))]
        return {
            "character_id": char["id"],
            "account_id": account_id,
            "active_conversation_id": active_id,
            "sessions": ordered,
        }
