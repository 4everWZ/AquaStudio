"""Goal-scoped consumption of local, account-bound inbox receipts."""

import json
import logging
import sqlite3
import time
from typing import Literal
from uuid import UUID, uuid5

from fastapi import HTTPException
from pydantic import Field

from ...core.models import StrictModel
from ...core.store import dump
from ..tasks.delivery import deliver_from_receipts
from ..tasks.edition_sources import EditionReference, read_edition_reference
from .comment_events import GoalCommentEvents
from .event_continuation import (
    authorize_prior_artifact,
    event_material,
    granted,
    prior_artifact_state,
    queue_private_work,
    rebind_watch_chat,
    watch_chat_origin,
)

log = logging.getLogger(__name__)
BATCH = 16


class EventGrant(StrictModel):
    source: Literal["bilibili_inbox"]
    sender_uid: str = Field(pattern=r"^[1-9][0-9]{0,19}$")
    epoch: int = Field(strict=True, ge=1)
    revision: int = Field(strict=True, ge=0)
    after_reply: str | None = Field(default=None, min_length=1, max_length=400)
    prior_artifact: EditionReference | None = None


class GoalEvents:
    def __init__(self, tasks):
        self.tasks, self.store = tasks, tasks.store
        self.retry_at = 0
        self.comments = GoalCommentEvents(tasks)
        self.store.db.executescript("""
            CREATE TABLE IF NOT EXISTS goal_event_watches(
                goal_id TEXT PRIMARY KEY REFERENCES creative_goals(id), scope TEXT NOT NULL,
                account TEXT NOT NULL, character TEXT NOT NULL, sender_uid TEXT NOT NULL,
                enabled INTEGER NOT NULL, revision INTEGER NOT NULL, cursor INTEGER NOT NULL, consumed_at REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS goal_event_enabled ON goal_event_watches(enabled,scope,consumed_at);
            CREATE TRIGGER IF NOT EXISTS goal_event_closed AFTER UPDATE OF closed ON creative_goals
            WHEN NEW.closed=1 BEGIN
                UPDATE goal_event_watches SET enabled=0,revision=revision+1 WHERE goal_id=NEW.id AND enabled=1;
            END;
        """)
        if "after_reply" not in {row[1] for row in self.store.db.execute("PRAGMA table_info(goal_event_watches)")}:
            self.store.execute("ALTER TABLE goal_event_watches ADD COLUMN after_reply TEXT")
        if "artifact_ref" not in {row[1] for row in self.store.db.execute("PRAGMA table_info(goal_event_watches)")}:
            self.store.execute("ALTER TABLE goal_event_watches ADD COLUMN artifact_ref TEXT")
        if "chat_origin" not in {row[1] for row in self.store.db.execute("PRAGMA table_info(goal_event_watches)")}:
            self.store.execute("ALTER TABLE goal_event_watches ADD COLUMN chat_origin TEXT")

    def get(self, identity):
        goal = self.tasks.workspace.goal(identity)
        if not goal or not self.tasks.current(identity):
            raise HTTPException(404, "找不到这个长期目标")
        scope = self.tasks.scope()
        row = self.store.one("SELECT * FROM goal_event_watches WHERE goal_id=?", (identity,))
        bound = bool(row and row["scope"] == dump(scope))
        return {"source": "bilibili_inbox", "account": scope[0], "character": scope[1] if self.tasks.identity else None,
                "epoch": scope[-1] if self.tasks.identity else None, "closed": bool(goal["closed"]),
                "enabled": bool(bound and row["enabled"] and not goal["closed"]),
                "sender_uid": row["sender_uid"] if bound else None, "revision": row["revision"] if row else 0,
                "cursor": row["cursor"] if bound else None, "after_reply": row["after_reply"] if bound else None,
                **prior_artifact_state(self.tasks, row, bound)}

    def configure(self, identity, grant, *, chat_origin=None):
        state = self.get(identity)
        if state["closed"] or grant.epoch != state["epoch"] or state["revision"] != grant.revision:
            raise HTTPException(409, "目标、授权或配置已变化，请刷新")
        if not state["account"] or state["account"] == grant.sender_uid:
            raise HTTPException(409, "须先核验接收账号，并指定另一位用户的 UID")
        if not self.store.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='dm_inbox'"):
            raise HTTPException(409, "私信收件箱未接入")
        if grant.after_reply and ("delegate_text" not in self.tasks.tools or not grant.after_reply.strip()):
            raise HTTPException(409, "请提供来信后要完成的私有文本工作")
        binding = authorize_prior_artifact(self.tasks, grant.prior_artifact, grant.after_reply)
        if (state["enabled"] and state["sender_uid"] == grant.sender_uid
                and state["after_reply"] == grant.after_reply
                and state["prior_artifact"] == (grant.prior_artifact.model_dump(mode="json") if binding else None)
                and (not binding or state["prior_artifact_available"])):
            rebind_watch_chat(self.tasks, "inbox", identity, grant.revision, chat_origin)
            return state
        scope = dump(self.tasks.scope())
        self.store.execute("""
            INSERT OR REPLACE INTO goal_event_watches(
                goal_id,scope,account,character,sender_uid,enabled,revision,cursor,consumed_at,after_reply,artifact_ref,chat_origin)
            SELECT ?,?,?,?,?,1,?,COALESCE(MAX(id),0),0,?,?,? FROM dm_inbox
        """, (identity, scope, state["account"], state["character"], grant.sender_uid, grant.revision + 1, grant.after_reply,
              dump(binding) if binding else None, chat_origin))
        self.tasks.wake.set()
        return self.get(identity)

    def disable(self, identity, revision):
        state = self.get(identity)
        if state["revision"] != revision:
            raise HTTPException(409, "配置已变化，请刷新")
        self.store.execute("UPDATE goal_event_watches SET enabled=0,after_reply=NULL,artifact_ref=NULL,chat_origin=NULL,revision=revision+1 "
                           "WHERE goal_id=? AND revision=? AND (enabled=1 OR after_reply IS NOT NULL)", (identity, revision))
        self.tasks.wake.set()
        return self.get(identity)

    def tick(self):
        if time.monotonic() < self.retry_at:
            return
        try:
            self.consume()
        except sqlite3.Error:
            self.retry_at = time.monotonic() + 5
            log.exception("私有事件跟踪未提交，将从原游标重试")

    def consume(self):
        self.comments.consume(self.record, BATCH)
        if not self.store.one("SELECT 1 FROM goal_event_watches WHERE enabled=1 LIMIT 1"):
            return
        scope = dump(self.tasks.scope())
        with self.store.db as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE goal_event_watches SET enabled=0,revision=revision+1 WHERE enabled=1 AND scope<>?", (scope,))
            watch = db.execute("""
                SELECT w.* FROM goal_event_watches w WHERE w.enabled=1 AND w.scope=? AND EXISTS (
                    SELECT 1 FROM dm_user_inbox m WHERE m.platform='bilibili' AND m.account_id=w.account
                    AND m.character_id=w.character AND m.platform_user_id=w.sender_uid AND m.id>w.cursor)
                ORDER BY w.consumed_at,w.goal_id LIMIT 1
            """, (scope,)).fetchone()
            if not watch:
                return
            receipts = db.execute("""
                SELECT id,message_id,content FROM dm_user_inbox WHERE platform='bilibili' AND account_id=? AND character_id=?
                AND platform_user_id=? AND id>? ORDER BY id LIMIT ?
            """, (watch["account"], watch["character"], watch["sender_uid"], watch["cursor"],
                  1 if watch["after_reply"] else BATCH)).fetchall()
            now = time.time()
            for receipt in receipts:
                event_key = dump(["bilibili_inbox", watch["account"], receipt["message_id"]])
                result = {"sender_uid": watch["sender_uid"], "account_id": watch["account"],
                          "message_id": receipt["message_id"], "inbox_id": receipt["id"]}
                if watch["after_reply"]:
                    self.queue_after_reply(db, watch, scope, event_key, result, receipt["content"], now)
                else:
                    self.record(db, watch["goal_id"], scope, event_key, "inbox_received", result,
                                f"UID {watch['sender_uid']} 的来信已入库", now,
                                chat_origin=watch_chat_origin(watch, "inbox"))
            db.execute(
                "UPDATE goal_event_watches SET cursor=?,consumed_at=?,enabled=?,revision=revision+? WHERE goal_id=?",
                (receipts[-1]["id"], now, 0 if watch["after_reply"] else 1, int(bool(watch["after_reply"])), watch["goal_id"]),
            )

    def queue_after_reply(self, db, watch, scope, source, receipt, body, now):
        queue_private_work(db, watch, scope, source, receipt, body, now, kind="inbox")

    def continuation_granted(self, task):
        return granted(self.store, self.tasks.scope(), task,
                       artifact_read=lambda binding: read_edition_reference(self.tasks, binding))

    def record(self, db, goal_id, scope, event_key, tool, result, title, now, *, notify=True, chat_origin=None):
        run_id = str(uuid5(UUID(goal_id), event_key))
        steps = [{"id": run_id, "revision": 1, "tool": tool, "arguments": {}, "result": result}]
        _, message = deliver_from_receipts(steps, 1)
        if not notify:
            message = title
        inserted = db.execute("""
            INSERT INTO agent_tasks(id,scope,goal,revision,status,steps,message,source_key,due,created,updated,creative_goal_id)
            VALUES(?,?,?,1,'completed',?,?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING
        """, (run_id, scope, title, dump(steps), message, event_key, now, now, now, goal_id))
        if inserted.rowcount and notify:
            self.tasks.workspace.notify(db, run_id, now)
            if self.tasks.record_chat_delivery:
                self.tasks.record_chat_delivery(db, {
                    "id": run_id, "scope": json.loads(scope), "revision": 1, "creative_goal_id": goal_id,
                    "event_chat_origin": chat_origin,
                }, "completed", steps, now)


def attach_goal_events(tasks):
    """Attach persistent goal and comment event watchers onto tasks."""
    events = tasks.goal_events = GoalEvents(tasks)
    tasks.validate_event_grant = events.continuation_granted
    tasks.event_material = lambda task: event_material(tasks, task)
    return events
