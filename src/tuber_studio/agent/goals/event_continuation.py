"""One-shot, private event continuations bound to the exact watch and receipt."""

import json
from uuid import UUID, uuid5

from fastapi import HTTPException

from ...core.comment_lifecycle import comment_withdrawn
from ...core.models import content_hash
from ...core.store import dump
from ..tasks.edition_sources import bind_edition_reference, read_edition_reference


def authorize_prior_artifact(tasks, reference, after_reply):
    if reference is None:
        return None
    if not after_reply or not after_reply.strip():
        raise HTTPException(422, "指定成果时须说明事件到达后要完成的私有工作")
    binding = bind_edition_reference(tasks, reference)
    if not binding:
        raise HTTPException(409, "指定成果版本当前不可用于私有工作，请重新选择")
    return binding


def prior_artifact_state(tasks, row, bound):
    binding = json.loads(row["artifact_ref"]) if bound and row["artifact_ref"] else None
    return {
        "prior_artifact": {key: binding[key] for key in ("task_id", "task_revision", "edition")} if binding else None,
        "prior_artifact_available": bool(binding and read_edition_reference(tasks, binding)),
    }


def event_material(tasks, task):
    binding = ((task.get("plan") or {}).get("event_grant") or {}).get("prior_artifact")
    if not binding:
        return None
    edition = None

    def read(authorized_binding):
        nonlocal edition
        edition = read_edition_reference(tasks, authorized_binding)
        return edition

    if not granted(tasks.store, tasks.scope(), task, artifact_read=read) or not edition:
        return None
    return {
        "id": str(uuid5(UUID(task["id"]), "authorized-prior-edition")),
        "revision": 0, "tool": "authorized_artifact_text", "arguments": {},
        "result": {
            "name": f"已选旧成果 {binding['task_id']} r{binding['task_revision']} v{binding['edition']}",
            "text": edition["body"],
        },
    }

def rebind_watch_chat(tasks, kind, goal_id, revision, chat_origin):
    """Same grant/source: change only its private delivery destination, never its event cursor."""
    if not chat_origin:
        return
    table = "goal_comment_watches" if kind == "comment" else "goal_event_watches"
    updated = tasks.store.execute(
        f"UPDATE {table} SET chat_origin=? WHERE goal_id=? AND scope=? AND revision=? AND enabled=1",
        (chat_origin, goal_id, dump(tasks.scope()), revision),
    )
    if updated.rowcount != 1:
        raise HTTPException(409, "事件授权已变化，请刷新")


def watch_chat_origin(watch, kind):
    # The request ID is supplied only by the authenticated Chat action, never a public grant payload.
    if watch["chat_origin"]:
        return {"request_id": watch["chat_origin"], "goal_id": watch["goal_id"],
                "kind": kind, "revision": watch["revision"]}
    return None


def queue_private_work(db, watch, scope, source, receipt, body, now, *, kind):
    run_id = str(uuid5(UUID(watch["goal_id"]), source))
    material = str(uuid5(UUID(run_id), "authorized-event-text"))
    is_comment = kind == "comment"
    source_tool = "comment_received" if is_comment else "inbox_received"
    material_tool = "authorized_comment_text" if is_comment else "authorized_inbox_text"
    text = body[:8000]
    if len(body) != len(text):
        text += "\n［事件后续内容已截断］"
    label = f"公开评论 {receipt['comment_id']} {receipt['url']}" if is_comment else f"来信 {receipt['message_id']}.txt"
    steps = [
        {"id": material, "revision": 0, "tool": material_tool, "arguments": {},
         "result": {"name": label, "text": text}},
        {"id": run_id, "revision": 1, "tool": source_tool, "arguments": {}, "result": receipt},
    ]
    goal = watch["after_reply"]
    binding = json.loads(watch["artifact_ref"]) if watch["artifact_ref"] else None
    plan = {"backend": "responses", "prior_goals": [],
            "event_grant": {"kind": kind, "goal_id": watch["goal_id"], "revision": watch["revision"] + 1,
                            "source": source, "body_hash": content_hash(body), "receipt": receipt,
                            **({"prior_artifact": binding} if binding else {}),
                            "chat_origin": watch_chat_origin(watch, kind)},
            "delegation_brief": {
                "goal": goal, "deliverable": "交回工坊私有文本成果；区分事件与明确选定的成果，仅据已绑定材料；缺少比较来源时须明确说明。",
                "read_tools": ["delegate_text"],
            }}
    db.execute("""
        INSERT OR IGNORE INTO agent_tasks(id,scope,goal,revision,status,steps,message,source_key,due,created,updated,
                                         creative_goal_id,plan)
        VALUES(?,?,?,1,'queued',?,'指定事件条件已到，已排入事先交办的私有文本工作。',?,?,?,?,?,?)
    """, (run_id, scope, goal, dump(steps), source, now, now, now, watch["goal_id"], dump(plan)))
    return run_id


def granted(store, scope, task, *, artifact_read=None):
    grant = (task.get("plan") or {}).get("event_grant") if isinstance(task.get("plan"), dict) else None
    if not grant:
        return True
    if task["scope"] != scope or task.get("creative_goal_id") != grant["goal_id"]:
        return False
    is_comment = grant["kind"] == "comment"
    if not is_comment and grant["kind"] != "inbox":
        return False
    table = "goal_comment_watches" if is_comment else "goal_event_watches"
    watch = store.one(
        f"SELECT w.* FROM {table} w JOIN creative_goals g ON g.id=w.goal_id "
        "WHERE w.goal_id=? AND g.closed=0 AND w.scope=? AND w.revision=? AND w.enabled=0 "
        "AND w.after_reply IS NOT NULL", (grant["goal_id"], dump(scope), grant["revision"]),
    )
    if not watch or task["id"] != str(uuid5(UUID(grant["goal_id"]), grant["source"])):
        return False
    origin = watch_chat_origin(watch, grant["kind"])
    if origin:
        origin["revision"] -= 1  # the one-shot consumption advanced its revision
    if origin != grant.get("chat_origin"):
        return False
    binding = json.loads(watch["artifact_ref"]) if watch["artifact_ref"] else None
    if binding != grant.get("prior_artifact"):
        return False
    receipt = grant["receipt"]
    if is_comment:
        if any(watch[key] != receipt[key] for key in ("resource", "root_id")):
            return False
        if comment_withdrawn(store, watch["account"], watch["resource"], watch["root_id"], receipt["comment_id"]):
            return False
        row = store.one(
            "SELECT text AS body FROM browsing_comment_timeline WHERE account_id=? AND character_id=? "
            "AND resource=? AND root_id=? AND comment_id=? AND author_uid=?",
            (watch["account"], watch["character"], receipt["resource"], receipt["root_id"],
             receipt["comment_id"], receipt["author_uid"]),
        )
    else:
        row = store.one(
            "SELECT content AS body FROM dm_user_inbox WHERE platform='bilibili' AND account_id=? "
            "AND character_id=? AND platform_user_id=? AND message_id=? AND id=?",
            (watch["account"], watch["character"], watch["sender_uid"], receipt["message_id"], receipt["inbox_id"]),
        )
    if not row or content_hash(row["body"]) != grant["body_hash"]:
        return False
    return not binding or bool(artifact_read and artifact_read(binding))
