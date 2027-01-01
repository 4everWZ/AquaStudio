"""Server-bound roles on a single operator's private board; no remote transport or owner tools."""

import asyncio
import time
from datetime import datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

from ...core.models import content_hash
from .tea_models import TeaPolicy, TeaTurn

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tea_members(
 room TEXT NOT NULL, actor TEXT NOT NULL, rev INTEGER NOT NULL, policy TEXT NOT NULL,
 PRIMARY KEY(room,actor));
CREATE TABLE IF NOT EXISTS tea_control_receipts(
 room TEXT NOT NULL,actor TEXT NOT NULL,rev INTEGER NOT NULL,previous TEXT NOT NULL,current TEXT NOT NULL,
 at REAL NOT NULL,PRIMARY KEY(room,actor,rev));
CREATE TABLE IF NOT EXISTS tea_posts(
 room TEXT NOT NULL, thread TEXT NOT NULL, n INTEGER NOT NULL, author TEXT NOT NULL, label TEXT NOT NULL,
 body TEXT NOT NULL, parent INTEGER NOT NULL, kind TEXT NOT NULL, op TEXT NOT NULL, at REAL NOT NULL,
 withdrawn INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(room,thread,n), UNIQUE(room,op));
CREATE TABLE IF NOT EXISTS tea_dependencies(
 room TEXT NOT NULL, thread TEXT NOT NULL, n INTEGER NOT NULL, source INTEGER NOT NULL,
 PRIMARY KEY(room,thread,n,source));
CREATE TABLE IF NOT EXISTS tea_visits(
 room TEXT NOT NULL, actor TEXT NOT NULL, thread TEXT NOT NULL, source INTEGER NOT NULL,
 state TEXT NOT NULL, draft TEXT NOT NULL, sig TEXT NOT NULL, grant_rev INTEGER NOT NULL, at REAL NOT NULL,
 PRIMARY KEY(room,actor,thread,source));
CREATE TABLE IF NOT EXISTS tea_books(
 room TEXT NOT NULL, thread TEXT NOT NULL, n INTEGER NOT NULL, PRIMARY KEY(room,thread));
"""


class TeaBoard:
    def __init__(self, runtime, *, clock=time.time):
        self.runtime, self.store, self.clock = runtime, runtime.store, clock
        self.lock = asyncio.Lock()
        with self.store._lock, self.store.db:
            self.store.db.executescript(_SCHEMA)

    def scope(self):
        grant = tuple(self.runtime.tasks.identity())
        if len(grant) != 6 or not grant[-2] or not grant[1]:
            raise ValueError("号主和当前角色尚未就绪")
        room = content_hash(["tea", grant[-2], grant[0]])
        actor = content_hash([grant[1], grant[2]])
        # A revoked or modified policy invalidates outstanding owner forms and in-flight decisions.
        policy = self.store.one("SELECT rev FROM tea_members WHERE room=? AND actor=?", (room, actor))
        return room, actor, content_hash([grant, policy["rev"] if policy else 0])

    def member(self):
        room, actor, _ = self.scope()
        row = self.store.one("SELECT rev,policy FROM tea_members WHERE room=? AND actor=?", (room, actor))
        return (row["rev"], TeaPolicy.model_validate_json(row["policy"])) if row else (0, TeaPolicy())

    def policy(self):
        return self.member()[1]

    def check(self, scope_token):
        if scope_token != self.scope()[2]:
            raise ValueError("账号、角色或授权范围已变化，请刷新")

    def configure_policy(self, patch):
        if set(patch) - {"mode", "interval_minutes", "daily_limit"}:
            raise ValueError("未知设置；自动发表必须经单独授权")
        return self._configure(patch)

    def _configure(self, patch):
        room, actor, _ = self.scope()
        with self.store._lock, self.store.db as db:
            rev, previous = self.member()
            policy = TeaPolicy.model_validate(previous.model_dump() | patch)
            if policy.mode != "compose":
                policy = policy.model_copy(update={"auto_local": False})
            if policy == previous:
                return policy
            db.execute(
                "INSERT OR REPLACE INTO tea_members VALUES(?,?,?,?)",
                (room, actor, rev + 1, policy.model_dump_json()),
            )
            db.execute(
                "INSERT INTO tea_control_receipts VALUES(?,?,?,?,?,?)",
                (room, actor, rev + 1, previous.model_dump_json(), policy.model_dump_json(), self.clock()),
            )
            db.execute(
                "UPDATE tea_visits SET state='expired',draft='' WHERE room=? AND actor=? AND state='draft'",
                (room, actor),
            )
        if agenda := getattr(self.runtime, "agenda", None):
            agenda.wake()
        return policy

    def grant(self, body):
        self.check(body.scope_token)
        if body.enabled and self.policy().mode != "compose":
            raise ValueError("请先允许当前角色参与，再单独授权自动发表")
        return self._configure({"auto_local": body.enabled})

    def reader(self):
        self.scope()  # The authenticated owner retains access to local posts when the actor stops visiting.

    def threads(self):
        self.reader()
        room, actor, _ = self.scope()
        return self.store.all(
            """
            SELECT root.thread, root.body AS title, root.withdrawn, COUNT(p.n)-1 AS replies, MAX(p.n) AS latest,
            MAX(p.at) AS at, COALESCE(b.n,0) AS bookmark FROM tea_posts root
            JOIN tea_posts p ON p.room=root.room AND p.thread=root.thread
            LEFT JOIN tea_books b ON b.room=root.room AND b.thread=root.thread
            WHERE root.room=? AND root.n=1 GROUP BY root.thread ORDER BY at DESC LIMIT 100""",
            (room,),
        )

    def posts(self, thread, *, after=0):
        self.reader()
        room, actor, _ = self.scope()
        return self.store.all(
            """
            SELECT n,parent,body,label,kind,withdrawn,at,CASE WHEN author=? OR kind='owner' THEN 1 ELSE 0 END AS managed
            FROM tea_posts WHERE room=? AND thread=? AND n>? ORDER BY n LIMIT 50""",
            (actor, room, thread, after),
        )

    def overview(self):
        room, actor, token = self.scope()
        policy = self.policy()
        result = {
            "scope_token": token,
            "visibility": "local_private",
            "delivery": "committed_local",
            "policy": policy.model_dump(),
            "threads": [],
            "drafts": [],
            "diary": [],
        }
        result.update(
            threads=self.threads(),
            drafts=self.store.all(
                """
                SELECT thread,source,draft FROM tea_visits WHERE room=? AND actor=? AND state='draft' ORDER BY at DESC LIMIT 50
                """,
                (room, actor),
            ),
            diary=self.store.all(
                """
                SELECT thread,n,parent,body,withdrawn,at FROM tea_posts WHERE room=? AND author=? AND kind='agent'
                ORDER BY at DESC LIMIT 50""",
                (room, actor),
            ),
        )
        return result

    def head(self, room, thread):
        return self.store.one(
            "SELECT * FROM tea_posts WHERE room=? AND thread=? ORDER BY n DESC LIMIT 1", (room, thread)
        )

    def _put(self, db, room, thread, author, label, text, parent, kind, op):
        found = self.store.one("SELECT thread,n FROM tea_posts WHERE room=? AND op=?", (room, op))
        if found:
            return found
        last = self.head(room, thread)
        n = (last["n"] if last else 0) + 1
        db.execute(
            "INSERT INTO tea_posts VALUES(?,?,?,?,?,?,?,?,?,?,0)",
            (room, thread, n, author, label, text, parent, kind, op, self.clock()),
        )
        if kind == "agent":
            db.execute(
                """INSERT OR IGNORE INTO tea_dependencies
               SELECT room,thread,?,n FROM tea_posts WHERE room=? AND thread=? AND n IN
               (1,?,(SELECT parent FROM tea_posts WHERE room=? AND thread=? AND n=?))""",
                (n, room, thread, parent, room, thread, parent),
            )
        db.execute(
            "UPDATE tea_visits SET state='expired',draft='' WHERE room=? AND thread=? AND state='draft' AND source<?",
            (room, thread, n),
        )
        return {"thread": thread, "n": n}

    def seed(self, body):
        self.check(body.scope_token)
        self.reader()
        room, _, _ = self.scope()
        text = body.text.strip()
        if not text:
            raise ValueError("话题不能为空")
        if self.policy().mode == "off":
            raise ValueError("请先为当前角色打开本地茶水间")
        op = "owner:" + body.request_id
        with self.store._lock, self.store.db as db:
            previous = self.store.one("SELECT thread,n,body FROM tea_posts WHERE room=? AND op=?", (room, op))
            if previous:
                if previous["body"] != text or (body.thread and previous["thread"] != body.thread):
                    raise ValueError("同一操作编号已用于另一条内容")
                return {"thread": previous["thread"], "n": previous["n"]}
            last = self.head(room, body.thread) if body.thread else None
            if body.thread and not last:
                raise ValueError("话题不存在")
            return self._put(
                db,
                room,
                body.thread or uuid4().hex,
                "owner",
                "号主",
                text,
                last["n"] if last else 0,
                "owner",
                op,
            )

    def guard_budget(self, room, actor, policy):
        now = self.clock()
        zone = getattr(getattr(self.runtime, "world_state", None), "timezone", lambda: "UTC")()
        midnight = (
            datetime.fromtimestamp(now, ZoneInfo(zone))
            .replace(hour=0, minute=0, second=0, microsecond=0)
            .timestamp()
        )
        used = self.store.one(
            "SELECT COUNT(*) AS n,MAX(at) AS at FROM tea_visits WHERE room=? AND actor=? AND at>=?",
            (room, actor, midnight),
        )
        prev = self.store.one("SELECT MAX(at) AS at FROM tea_visits WHERE room=? AND actor=?", (room, actor))
        return used["n"] < policy.daily_limit and (
            prev["at"] is None or now - prev["at"] >= 60 * policy.interval_minutes
        )

    def candidate(self):
        room, actor, _ = self.scope()
        _, policy = self.member()
        if policy.mode == "off" or not self.guard_budget(room, actor, policy):
            return None
        return self.store.one(
            """SELECT p.* FROM tea_posts p WHERE p.room=? AND p.author<>? AND p.withdrawn=0
            AND p.n=(SELECT MAX(t.n) FROM tea_posts t WHERE t.room=p.room AND t.thread=p.thread)
            AND NOT EXISTS(SELECT 1 FROM tea_posts r WHERE r.room=p.room AND r.thread=p.thread AND r.n IN (1,p.parent) AND r.withdrawn=1)
            AND NOT EXISTS(SELECT 1 FROM tea_visits v WHERE v.room=p.room AND v.actor=? AND v.thread=p.thread AND v.source=p.n)
            ORDER BY p.at ASC LIMIT 1""",
            (room, actor, actor),
        )

    def evidence(self, room, thread, source):
        # Address and provenance define this request: original topic, parent and the incoming floor.
        rows = self.store.all(
            """SELECT p.n,p.parent,p.label,p.body,p.withdrawn FROM tea_posts p
            WHERE p.room=? AND p.thread=? AND p.n IN (1,?,
            (SELECT parent FROM tea_posts x WHERE x.room=p.room AND x.thread=p.thread AND x.n=?)) ORDER BY p.n""",
            (room, thread, source, source),
        )
        return rows, content_hash(rows)

    def _valid(self, room, thread, source, sig):
        last = self.head(room, thread)
        rows, now_sig = self.evidence(room, thread, source)
        return bool(
            last and last["n"] == source and rows and not any(r["withdrawn"] for r in rows) and sig == now_sig
        )

    async def visit(self, decide, *, ready=lambda: True):
        async with self.lock:
            if not ready() or not (row := self.candidate()):
                return
            room, actor, token = self.scope()
            thread, n = row["thread"], row["n"]
            rev, policy_before = self.member()
            evidence, sig = self.evidence(room, thread, n)
            if any(r["withdrawn"] for r in evidence):
                return
            if policy_before.mode == "read":
                with self.store._lock, self.store.db as db:
                    if self.member()[0] == rev and self._valid(room, thread, n, sig) and ready():
                        db.execute(
                            "INSERT OR IGNORE INTO tea_visits VALUES(?,?,?,?,?,?,?,?,?)",
                            (room, actor, thread, n, "seen", "", sig, rev, self.clock()),
                        )
                return
            # Reserve the immutable source and charge its budget before asking the model. A timeout,
            # malformed decision, mid-turn revocation or restart must not spend repeatedly on this floor.
            with self.store._lock, self.store.db as db:
                if (
                    self.scope() != (room, actor, token)
                    or not self._valid(room, thread, n, sig)
                    or not self.guard_budget(room, actor, policy_before)
                    or not ready()
                ):
                    return
                attempt = db.execute(
                    "INSERT OR IGNORE INTO tea_visits VALUES(?,?,?,?,?,?,?,?,?)",
                    (room, actor, thread, n, "attempted", "", sig, rev, self.clock()),
                )
                if not attempt.rowcount:
                    return
            answer = TeaTurn.model_validate(await decide(evidence))
            text = answer.text.strip()
            reply = answer.choice == "reply" and bool(text and answer.contribution.strip())
            if text in [r["body"] for r in evidence]:
                reply = False
            if not ready() or self.scope() != (room, actor, token):
                return
            with self.store._lock, self.store.db as db:
                current, policy = self.member()
                if current != rev or policy.mode != "compose" or not self._valid(room, thread, n, sig):
                    return
                state = "quiet" if not reply else ("posted" if policy.auto_local else "draft")
                new = db.execute(
                    """UPDATE tea_visits SET state=?,draft=? WHERE room=? AND actor=? AND thread=?
                       AND source=? AND state='attempted' AND grant_rev=? AND sig=?""",
                    (state, text if state == "draft" else "", room, actor, thread, n, rev, sig),
                )
                if new.rowcount and state == "posted":
                    self._put(
                        db,
                        room,
                        thread,
                        actor,
                        self.runtime.character["name"],
                        text,
                        n,
                        "agent",
                        f"visit:{actor}:{thread}:{n}",
                    )

    def action(self, body):
        self.check(body.scope_token)
        self.reader()
        room, actor, _ = self.scope()
        t, n = body.thread, body.number
        with self.store._lock, self.store.db as db:
            row = self.store.one("SELECT * FROM tea_posts WHERE room=? AND thread=? AND n=?", (room, t, n))
            if not row:
                raise ValueError("楼层不存在")
            if body.kind == "bookmark":
                db.execute("INSERT OR REPLACE INTO tea_books VALUES(?,?,?)", (room, t, n))
                return
            if body.kind == "withdraw":
                if row["author"] != actor and row["kind"] != "owner":
                    raise ValueError("只可撤回号主或当前角色的发言")
                # Retain immutable floor/author/receipt, suppress the local body and derived quotations.
                db.execute(
                    """WITH RECURSIVE affected(floor) AS (
                    SELECT ? UNION SELECT d.n FROM tea_dependencies d JOIN affected a ON d.source=a.floor
                    WHERE d.room=? AND d.thread=?
                ) UPDATE tea_posts SET body='',withdrawn=1 WHERE room=? AND thread=? AND n IN
                (SELECT floor FROM affected)""",
                    (n, room, t, room, t),
                )
                db.execute(
                    "UPDATE tea_visits SET state='expired',draft='' WHERE room=? AND thread=? AND state='draft'",
                    (room, t),
                )
                return
            v = self.store.one(
                "SELECT * FROM tea_visits WHERE room=? AND actor=? AND thread=? AND source=?",
                (room, actor, t, n),
            )
            if not v or v["state"] != "draft":
                if v and (
                    (body.kind == "approve" and v["state"] == "posted")
                    or (body.kind == "discard" and v["state"] == "discarded")
                ):
                    return
                raise ValueError("草稿已失效")
            if body.kind == "approve":
                rev, policy = self.member()
                if policy.mode != "compose" or rev != v["grant_rev"] or not self._valid(room, t, n, v["sig"]):
                    raise ValueError("原楼或授权已变化，请重新核对")
                self._put(
                    db,
                    room,
                    t,
                    actor,
                    self.runtime.character["name"],
                    v["draft"],
                    n,
                    "agent",
                    f"visit:{actor}:{t}:{n}",
                )
            db.execute(
                "UPDATE tea_visits SET state=?,draft='' WHERE room=? AND actor=? AND thread=? AND source=?",
                ("posted" if body.kind == "approve" else "discarded", room, actor, t, n),
            )
