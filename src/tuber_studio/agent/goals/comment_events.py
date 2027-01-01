"""Private goal notifications for new verified rows in a selected public thread."""

import json
import re
import time

from fastapi import HTTPException
from pydantic import Field

from ...core.comment_lifecycle import comment_withdrawn
from ...core.models import StrictModel
from ...core.store import dump
from ...operations.facade import comment_href, ensure_comment_timeline
from ..tasks.edition_sources import EditionReference
from .event_continuation import (
    authorize_prior_artifact,
    prior_artifact_state,
    queue_private_work,
    rebind_watch_chat,
    watch_chat_origin,
)


class CommentWatch(StrictModel):
    resource: str = Field(pattern=r"^(BV[0-9A-Za-z]{10}|dynamic:[1-9][0-9]{0,19})$")
    root_id: str = Field(pattern=r"^[1-9][0-9]{0,19}$")
    epoch: int = Field(strict=True, ge=1)
    revision: int = Field(strict=True, ge=0)
    after_reply: str | None = Field(default=None, min_length=1, max_length=400)
    prior_artifact: EditionReference | None = None
    author_uid: str | None = Field(default=None, pattern=r"^[1-9][0-9]{0,19}$")
    contains_all: list[str] = Field(default_factory=list, max_length=8)
    require_https_link: bool = False


class GoalCommentEvents:
    def __init__(self, tasks):
        self.tasks, self.store = tasks, tasks.store
        self.store.db.executescript("""
            CREATE TABLE IF NOT EXISTS goal_comment_watches(
                goal_id TEXT PRIMARY KEY REFERENCES creative_goals(id), scope TEXT NOT NULL,
                account TEXT NOT NULL, character TEXT NOT NULL, resource TEXT NOT NULL, root_id TEXT NOT NULL,
                enabled INTEGER NOT NULL, revision INTEGER NOT NULL);
            CREATE INDEX IF NOT EXISTS goal_comment_thread ON goal_comment_watches(account,character,resource,root_id)
                WHERE enabled=1;
            CREATE TABLE IF NOT EXISTS goal_pending_comments(
                id INTEGER PRIMARY KEY, goal_id TEXT NOT NULL REFERENCES goal_comment_watches(goal_id),
                revision INTEGER NOT NULL, comment_id TEXT NOT NULL, author_uid TEXT NOT NULL,
                UNIQUE(goal_id,revision,comment_id));
            CREATE TRIGGER IF NOT EXISTS goal_comment_closed AFTER UPDATE OF closed ON creative_goals
                WHEN NEW.closed=1 BEGIN
                UPDATE goal_comment_watches SET enabled=0,revision=revision+1 WHERE goal_id=NEW.id AND enabled=1;
            END;
            CREATE TRIGGER IF NOT EXISTS goal_comment_reconfigured AFTER UPDATE OF revision ON goal_comment_watches
                BEGIN DELETE FROM goal_pending_comments WHERE goal_id=NEW.goal_id AND revision<>NEW.revision; END;
        """)
        columns = {row[1] for row in self.store.db.execute("PRAGMA table_info(goal_comment_watches)")}
        for column, ddl in {
            "after_reply": "TEXT", "author_uid": "TEXT", "artifact_ref": "TEXT", "chat_origin": "TEXT",
            "contains_all": "TEXT NOT NULL DEFAULT '[]'", "require_https_link": "INTEGER NOT NULL DEFAULT 0",
        }.items():
            if column not in columns:
                self.store.execute(f"ALTER TABLE goal_comment_watches ADD COLUMN {column} {ddl}")

    def get(self, identity):
        goal = self.tasks.workspace.goal(identity)
        if not goal or not self.tasks.current(identity):
            raise HTTPException(404, "找不到这个长期目标")
        scope = self.tasks.scope()
        row = self.store.one("SELECT * FROM goal_comment_watches WHERE goal_id=?", (identity,))
        bound = bool(row and row["scope"] == dump(scope))
        return {"account": scope[0], "character": scope[1], "epoch": scope[-1] if self.tasks.identity else None,
                "closed": bool(goal["closed"]), "revision": row["revision"] if row else 0,
                "enabled": bool(bound and row["enabled"] and not goal["closed"]),
                "resource": row["resource"] if bound else None, "root_id": row["root_id"] if bound else None,
                "after_reply": row["after_reply"] if bound else None, "author_uid": row["author_uid"] if bound else None,
                "contains_all": json.loads(row["contains_all"]) if bound else [],
                "require_https_link": bool(bound and row["require_https_link"]),
                **prior_artifact_state(self.tasks, row, bound)}

    def configure(self, identity, grant, *, chat_origin=None):
        state = self.get(identity)
        if (state["closed"] or not state["account"] or state["epoch"] != grant.epoch
                or state["revision"] != grant.revision):
            raise HTTPException(409, "目标、账号或授权已变化，请刷新")
        if comment_withdrawn(self.store, state["account"], grant.resource, grant.root_id, grant.root_id):
            raise HTTPException(409, "原评论楼已确认撤回，不能建立新事件跟踪")
        if grant.after_reply and ("delegate_text" not in self.tasks.tools or not grant.after_reply.strip()):
            raise HTTPException(409, "请提供评论到达后要完成的私有文本工作")
        if any(not term.strip() or len(term) > 120 for term in grant.contains_all):
            raise HTTPException(422, "关键词须为非空原文且不超过 120 字")
        if grant.author_uid == state["account"]:
            raise HTTPException(422, "请指定另一位用户的 UID")
        binding = authorize_prior_artifact(self.tasks, grant.prior_artifact, grant.after_reply)
        keys = ("resource", "root_id", "after_reply", "author_uid", "contains_all", "require_https_link")
        if (state["enabled"] and all(state[key] == getattr(grant, key) for key in keys)
                and state["prior_artifact"] == (grant.prior_artifact.model_dump(mode="json") if binding else None)
                and (not binding or state["prior_artifact_available"])):
            rebind_watch_chat(self.tasks, "comment", identity, grant.revision, chat_origin)
            return state
        scope = dump(self.tasks.scope())
        with self.store.db as db:
            db.execute("BEGIN IMMEDIATE")
            ensure_comment_timeline(self.store)
            db.execute("""
                CREATE TRIGGER IF NOT EXISTS goal_observed_comment AFTER INSERT ON browsing_comment_timeline BEGIN
                    INSERT OR IGNORE INTO goal_pending_comments(goal_id,revision,comment_id,author_uid)
                    SELECT w.goal_id,w.revision,NEW.comment_id,NEW.author_uid FROM goal_comment_watches w
                    WHERE w.enabled=1 AND w.account=NEW.account_id AND w.character=NEW.character_id
                    AND w.resource=NEW.resource AND w.root_id=NEW.root_id AND NEW.author_uid<>w.account;
                END
            """)
            db.execute("""
                INSERT INTO goal_comment_watches(
                    goal_id,scope,account,character,resource,root_id,enabled,revision,
                    after_reply,author_uid,contains_all,require_https_link,artifact_ref,chat_origin)
                VALUES(?,?,?,?,?,?,1,?,?,?,?,?,?,?)
                ON CONFLICT(goal_id) DO UPDATE SET scope=excluded.scope,account=excluded.account,
                    character=excluded.character,resource=excluded.resource,root_id=excluded.root_id,
                    enabled=1,revision=excluded.revision,after_reply=excluded.after_reply,author_uid=excluded.author_uid,
                    contains_all=excluded.contains_all,require_https_link=excluded.require_https_link,
                    artifact_ref=excluded.artifact_ref,chat_origin=excluded.chat_origin
            """, (identity, scope, state["account"], state["character"], grant.resource, grant.root_id,
                  grant.revision + 1, grant.after_reply, grant.author_uid, dump(grant.contains_all), int(grant.require_https_link),
                  dump(binding) if binding else None, chat_origin))
        self.tasks.wake.set()
        return self.get(identity)

    def disable(self, identity, revision):
        state = self.get(identity)
        if state["revision"] != revision:
            raise HTTPException(409, "配置已变化，请刷新")
        self.store.execute("UPDATE goal_comment_watches SET enabled=0,after_reply=NULL,artifact_ref=NULL,chat_origin=NULL,revision=revision+1 "
                           "WHERE goal_id=? AND revision=? AND (enabled=1 OR after_reply IS NOT NULL)", (identity, revision))
        self.tasks.wake.set()
        return self.get(identity)

    def consume(self, record, limit):
        if not self.store.one("SELECT 1 FROM goal_comment_watches WHERE enabled=1 LIMIT 1"):
            return
        scope = dump(self.tasks.scope())
        with self.store.db as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE goal_comment_watches SET enabled=0,revision=revision+1 WHERE enabled=1 AND scope<>?", (scope,))
            rows = db.execute("""
                SELECT p.id,p.comment_id,p.author_uid AS observed_uid,w.*,t.text
                FROM goal_pending_comments p JOIN goal_comment_watches w ON w.goal_id=p.goal_id
                JOIN browsing_comment_timeline t ON t.account_id=w.account AND t.character_id=w.character
                    AND t.resource=w.resource AND t.root_id=w.root_id AND t.comment_id=p.comment_id
                    AND t.author_uid=p.author_uid
                WHERE w.enabled=1 AND w.scope=? AND w.revision=p.revision ORDER BY p.id LIMIT ?
            """, (scope, limit)).fetchall()
            now = time.time()
            consumed = set()
            for row in rows:
                if row["goal_id"] in consumed:
                    continue
                result = {key: row[key] for key in ("resource", "root_id", "comment_id")}
                result["author_uid"] = row["observed_uid"]
                result.update(account_id=row["account"], url=comment_href(row["resource"], row["comment_id"]))
                event_key = dump(["bilibili_comment_thread", row["account"], row["resource"], row["root_id"], row["comment_id"]])
                title = f"{row['resource']} 楼 {row['root_id']} 收到 UID {row['observed_uid']} 的评论 {row['comment_id']}"
                result["message"] = title
                matches = ((not row["author_uid"] or row["author_uid"] == row["observed_uid"])
                           and all(term in row["text"] for term in json.loads(row["contains_all"]))
                           and (not row["require_https_link"] or re.search(
                               r"https://[^\s<>，。！？；、]+", row["text"])))
                if comment_withdrawn(self.store, row["account"], row["resource"], row["root_id"], row["comment_id"]):
                    title = "原生评论已确认撤回，仅保留历史事件"
                    record(db, row["goal_id"], scope, event_key, "comment_received",
                           result | {"message": title, "source_withdrawn": True}, title, now, notify=False)
                elif not matches:
                    title = "评论未满足已指定的全部条件，已跳过"
                    record(db, row["goal_id"], scope, event_key, "comment_received",
                           result | {"message": title, "condition_matched": False}, title, now, notify=False)
                elif row["after_reply"]:
                    queue_private_work(db, row, scope, event_key, result, row["text"], now, kind="comment")
                    db.execute("UPDATE goal_comment_watches SET enabled=0,revision=revision+1 WHERE goal_id=?",
                               (row["goal_id"],))
                    consumed.add(row["goal_id"])
                else:
                    record(db, row["goal_id"], scope, event_key, "comment_received", result, title, now,
                           chat_origin=watch_chat_origin(row, "comment"))
                db.execute("DELETE FROM goal_pending_comments WHERE id=?", (row["id"],))
