import asyncio
import json
import sqlite3
from dataclasses import replace
from uuid import uuid4

import httpx
import pytest

from tuber_studio.agent.goals.events import BATCH, EventGrant, GoalEvents
from tuber_studio.agent.tasks.delivery import PrivateDelivery, evidence_index
from tuber_studio.agent.tasks.identity import TaskIdentity
from tuber_studio.agent.tasks.runtime import TaskRuntime
from tuber_studio.app import create_app
from tuber_studio.core.store import Store
from tuber_studio.infra.inference.responses_provider import FunctionCall, ResponseTurn
from tuber_studio.operations.channels.comments.timeline import observe_thread


@pytest.fixture
def studio(settings):
    app = create_app(settings)
    app.state.browsing.discovery.remember_account("100")
    tasks = app.state.runtime.tasks
    goal = str(uuid4())
    task = tasks.create(goal, "私有原话不应附带给事件消费")
    tasks.workspace.promote(task)
    tasks._save(task, status="cancelled")
    yield app, tasks, goal
    app.state.store.close()


def incoming(app, key, *, sender="200", account="100", outgoing=False, body="只有收件箱可以读到的正文"):
    row = {"msg_key": key, "msg_seqno": key, "msg_type": 1, "sender_uid": account if outgoing else sender,
           "receiver_id": sender if outgoing else account, "timestamp": 1700000000,
           "content": {"content": body}}
    return app.state.messages._ingest_history([row], sender, account, "不作为授权依据的昵称")


def grant(tasks, goal, sender="200"):
    state = tasks.goal_events.get(goal)
    return EventGrant(source="bilibili_inbox", epoch=state["epoch"], revision=state["revision"], sender_uid=sender)


@pytest.mark.parametrize("event_kind", ["inbox", "comment"])
async def test_next_authorized_reply_starts_private_work_and_delivers_to_original_conversation(studio, monkeypatch, event_kind):
    app, tasks, goal = studio
    monkeypatch.setenv("TUBER_ADMIN_TOKEN", "fixture-only")
    scope = tasks.scope()
    tasks.store.execute("INSERT INTO operator_chat_turns VALUES(?,?,?,?,?,?)", (
        goal, scope[1], scope[2], "到回信以后帮我整理确认邮件",
        json.dumps({"card": {"type": "agent_task", "data": {"id": goal}}, "account_id": scope[0],
                    "owner_source": scope[-2], "conversation_id": scope[1]}), 1,
    ))
    service = tasks.goal_events
    if event_kind == "inbox":
        service.configure(goal, grant(tasks, goal).model_copy(update={"after_reply": "整理一份私有确认邮件"}))
        incoming(app, 1, sender="300")
        service.consume()
        assert len(tasks.workspace.runs(goal)) == 1
        incoming(app, 2)
        incoming(app, 3)
    else:
        from tuber_studio.agent.goals.comment_events import CommentWatch
        state = service.comments.get(goal)
        service.comments.configure(goal, CommentWatch(resource="BV1d8pU6xEZX", root_id="42",
                epoch=state["epoch"], revision=state["revision"], author_uid="200", contains_all=["正文"],
                after_reply="整理一份私有确认邮件"))
        observe(tasks, 2, text="只有收件箱可以读到的正文")
        observe(tasks, 3, text="只有收件箱可以读到的正文")
    service.consume()
    service.consume()
    _, queued = tasks.workspace.runs(goal)
    assert queued["status"] == "queued"

    async def planner(*, input, tools, **kwargs):
        allowed = {tool["name"] for tool in tools}
        assert allowed == {"delegate_text", "submit_materials", "ask_owner"}
        payload = json.loads(input[1]["content"])
        source, = [key for key, content in payload["saved_evidence"].items() if "只有收件箱" in content]
        output = next((item for item in input if item.get("type") == "function_call_output"), None)
        if output:
            assert json.loads(output["output"])["receipt"]["draft"] == "确认邮件草稿"
            call = FunctionCall("submit", "submit_materials", {
                "items": [{"title": "确认邮件草稿", "rationale": "来信已经入库", "sources": [source]}], "gaps": [],
            })
        else:
            call = FunctionCall("write", "delegate_text", {"objective": "拟一份确认邮件", "sources": [source]})
        return ResponseTurn("planner", (call,), "", {})

    async def write(request, args):
        assert "只有收件箱可以读到的正文" in evidence_index(request.receipts)[args.sources[0]]
        return {"draft": "确认邮件草稿", "sources": args.sources, "response_id": "writer"}

    async def edit(task, evidence):
        return PrivateDelivery.model_validate(task["plan"]["candidate"])

    tasks.responses_client = lambda: planner
    tasks.tools["delegate_text"] = replace(tasks.tools["delegate_text"], run=write)
    tasks.edit_delivery = edit
    for _ in range(5):
        task = tasks.current(queued["id"])
        if task["status"] in {"completed", "failed"}:
            break
        await tasks._advance(task)
    assert tasks.current(queued["id"])["status"] == "completed"
    assert tasks.workspace.latest(queued["id"])
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                 headers={"Authorization": "Bearer fixture-only"}) as client:
        turns = (await client.get("/api/v1/agent/chat")).raise_for_status().json()["turns"]
    delivered, = [turn for turn in turns if turn.get("task_delivery")]
    assert delivered["task_delivery"]["task_id"] == queued["id"]
    assert "确认邮件草稿" in delivered["reply_text"]
    assert not tasks.store.all("SELECT id FROM dm_attempts")
    if event_kind == "comment":
        from tuber_studio.agent.tasks.edition_sources import EditionReference, bind_edition_reference
        from tuber_studio.core.comment_lifecycle import remember_withdrawal
        task_id = queued["id"]
        edition = tasks.workspace.latest(task_id)
        coordinate = EditionReference(task_id=task_id, task_revision=edition["task_revision"], edition=edition["edition"])
        assert bind_edition_reference(tasks, coordinate)
        key = f"edition_comment_origin:{task_id}:1"
        assert tasks.store.get(key) == {"account_id": "100", "resource": "BV1d8pU6xEZX", "root_id": "42", "comment_id": "2"}
        remember_withdrawal(tasks.store, "101", "BV1d8pU6xEZX", "42", "2")
        remember_withdrawal(tasks.store, "100", "BV1d8pU6xEZX", "42", "3")
        assert bind_edition_reference(tasks, coordinate)
        remember_withdrawal(tasks.store, "100", "BV1d8pU6xEZX", "42", "2")
        assert not tasks.edition_recallable(task_id, 1)
        assert bind_edition_reference(tasks, coordinate) is None
        # Pre-upgrade completed editions can still rely on their provable retained same-version grant.
        tasks.store.execute("DELETE FROM kv WHERE key=?", (key,))
        assert not tasks.edition_recallable(task_id, 1)
        assert tasks.edition_recallable(task_id, 1, historical=True)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                     headers={"Authorization": "Bearer fixture-only"}) as client:
            artifact = f"/api/v1/agent/tasks/{task_id}/artifacts/1/{edition['edition']}"
            assert (await client.get(artifact)).status_code == 200
            assert "确认邮件草稿" in (await client.get(artifact + "?download=true")).raise_for_status().text
            historical = (await client.get("/api/v1/agent/chat")).raise_for_status().json()["turns"]
            assert any("确认邮件草稿" in turn.get("reply_text", "") for turn in historical)
            response = await client.post("/api/v1/agent/chat", json={"request_id": str(uuid4()),
                "message": "引用这项资料继续工作", "reply_to_message_id": delivered["assistant_message_id"]})
            assert response.status_code == 409, response.text



async def test_inbox_event_worker_readback_filters_and_never_replies(studio, monkeypatch):
    app, tasks, goal = studio
    monkeypatch.setenv("TUBER_ADMIN_TOKEN", "fixture-only")
    incoming(app, 1)
    url = f"/api/v1/agent/tasks/{goal}/goal/events"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as owner:
        assert (await owner.get(url)).status_code == 401
        owner.headers["Authorization"] = "Bearer fixture-only"
        payload = grant(tasks, goal).model_dump()
        assert (await owner.put(url, json=payload | {"sender_uid": "*"})).status_code == 422
        assert (await owner.put(url, json=payload | {"source": "shell"})).status_code == 422
        assert (await owner.put(url, json=payload | {"sender_uid": "100"})).status_code == 409
        assert (await owner.put(url, json=payload)).json()["enabled"]
        assert incoming(app, 2, outgoing=True) == 0
        incoming(app, 8)
        tasks.store.execute("UPDATE dm_inbox SET source_kind='service' WHERE message_id='8'")
        incoming(app, 3, sender="300")
        incoming(app, 4, account="999")
        incoming(app, 7)
        tasks.store.execute("UPDATE dm_inbox SET character_id='another-role' WHERE message_id='7'")
        incoming(app, 5)
        assert incoming(app, 5) == 0
        active = (await owner.get(url)).json()
        assert (await owner.put(url, json=payload)).status_code == 409
        repeated = await owner.put(url, json=payload | {"revision": active["revision"]})
        assert repeated.json()["cursor"] == active["cursor"]
        assert (await owner.delete(url, params={"revision": 0})).status_code == 409
        tasks.start()
        try:
            async with asyncio.timeout(3):
                while not (await owner.get("/api/v1/agent/attention")).json()["count"]:
                    await asyncio.sleep(0.02)
        finally:
            await tasks.close()
        listing = (await owner.get("/api/v1/agent/tasks")).json()
        notice, = listing["attention"]
        task_url = "/api/v1/agent/tasks/" + notice["id"]
        detail = (await owner.get(task_url)).json()
        receipt = detail["steps"][0]["result"]
        assert receipt["message_id"] == "5" and receipt["sender_uid"] == "200" and receipt["account_id"] == "100"
        assert detail["status"] == "completed" and "消息 ID：5" in detail["message"]
        assert "只有收件箱" not in str(detail) and "私有原话" not in str(detail["steps"])
        assert (await owner.delete(task_url + "/attention", params={"updated": detail["attention"]})).status_code == 200
        assert (await owner.get("/api/v1/agent/attention")).json() == {"count": 0}
        state = (await owner.get(url)).json()
        assert (await owner.delete(url, params={"revision": state["revision"]})).json()["enabled"] is False
        incoming(app, 6)
        tasks.goal_events.consume()
        assert len(tasks.workspace.runs(goal)) == 2
        assert not tasks.store.all("SELECT id FROM dm_attempts") and not tasks.store.all("SELECT id FROM dm_drafts")


def test_cursor_and_notices_commit_together_resume_after_process_loss(studio, settings, monkeypatch):
    app, tasks, goal = studio
    service = tasks.goal_events
    service.configure(goal, grant(tasks, goal))
    for key in reversed(range(1, BATCH + 4)):
        incoming(app, key)
    original = tasks.workspace.notify
    with monkeypatch.context() as patch:
        def fail(db, identity, updated):
            original(db, identity, updated)
            raise sqlite3.IntegrityError("fixture")

        patch.setattr(tasks.workspace, "notify", fail)
        with pytest.raises(sqlite3.IntegrityError):
            service.consume()
    assert service.get(goal)["cursor"] == 0 and not tasks.store.all("SELECT * FROM creative_attention")
    service.consume()
    assert len(tasks.workspace.runs(goal)) == 1 + BATCH
    tasks.store.close()
    reopened = Store(settings.runtime / "studio.sqlite3", [])
    try:
        restored = TaskRuntime(reopened, TaskIdentity(reopened, lambda: "whale", lambda: ["100", "whale", 1, None]), None)
        consumer = GoalEvents(restored)
        consumer.consume()
        assert len(reopened.all("SELECT * FROM creative_attention")) == BATCH + 3
        reopened.execute("UPDATE goal_event_watches SET cursor=0")
        consumer.consume()
        consumer.consume()
        assert len(restored.workspace.runs(goal)) == BATCH + 4
        assert consumer.get(goal)["cursor"] == BATCH + 3
    finally:
        reopened.close()


@pytest.mark.parametrize("invalidate", ["switch_back", "edit_role", "close", "replace"])
def test_pending_events_not_delivered_under_changed_grant(studio, invalidate):
    app, tasks, goal = studio
    service = tasks.goal_events
    service.configure(goal, grant(tasks, goal))
    incoming(app, 1)
    if invalidate == "switch_back":
        app.state.browsing.discovery.remember_account("300")
        app.state.browsing.discovery.remember_account("100")
    elif invalidate == "edit_role":
        tasks.store.replace_character(tasks.store.character() | {"name": "修订"})
    elif invalidate == "close":
        tasks.workspace.close(goal, tasks.executable)
    else:
        service.configure(goal, grant(tasks, goal, sender="300"))
        incoming(app, 2, sender="200")
    service.consume()
    assert service.get(goal)["enabled"] == (invalidate == "replace")
    assert not tasks.store.all("SELECT task_id FROM creative_attention")


def observe(tasks, comment, *, resource="BV1d8pU6xEZX", root="42", uid="200", account="100",
            via="visit", text="只保留在评论原出处", **extra):
    row = {"account_id": account, "character_id": "whale", "id": via, **extra}
    with tasks.store.db:
        observe_thread(tasks.store, row, resource, [{"comment_id": str(comment), "thread_id": root,
                       "user_id": uid, "text": text}], via=via)


async def test_comment_watch_deduplicates_verified_observations_and_restarts(studio, settings, monkeypatch):
    app, tasks, goal = studio
    monkeypatch.setenv("TUBER_ADMIN_TOKEN", "fixture-only")
    path = f"/api/v1/agent/tasks/{goal}/goal/comment-events"
    observe(tasks, 1)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as owner:
        assert (await owner.get(path)).status_code == 401
        owner.headers["Authorization"] = "Bearer fixture-only"
        state = (await owner.get(path)).json()
        body = {"resource": "BV1d8pU6xEZX", "root_id": "42", "epoch": state["epoch"], "revision": state["revision"]}
        assert (await owner.put(path, json=body | {"resource": "*"})).status_code == 422
        watch = (await owner.put(path, json=body)).json()
        assert watch["enabled"] and watch["root_id"] == "42"
        assert (await owner.put(path, json=body)).status_code == 409
        observe(tasks, 1, via="again")
        observe(tasks, 2, uid="100")
        observe(tasks, 3, account="999")
        observe(tasks, 4, root="12")
        observe(tasks, 5, resource="dynamic:987")
        observe(tasks, 6, character_id="other")
        observe(tasks, 7, preview=True)
        observe(tasks, 8)
        observe(tasks, 8, via="different_source")
        assert tasks.store.all("SELECT comment_id FROM goal_pending_comments") == [{"comment_id": "8"}]
        assert (await owner.put(path, json=body | {"revision": watch["revision"]})).json() == watch
    tasks.store.close()
    reopened = Store(settings.runtime / "studio.sqlite3", [])
    try:
        restored = TaskRuntime(reopened, TaskIdentity(reopened, lambda: "whale", lambda: ["100", "whale", 1, None]), None)
        events = GoalEvents(restored)
        with monkeypatch.context() as patch:
            def fail(*args):
                raise sqlite3.IntegrityError("fixture")
            patch.setattr(restored.workspace, "notify", fail)
            with pytest.raises(sqlite3.IntegrityError):
                events.consume()
        assert not reopened.all("SELECT * FROM creative_attention")
        original, = reopened.all("SELECT * FROM goal_pending_comments")
        events.consume()
        notice, = reopened.all("SELECT task_id FROM creative_attention")
        detail = restored.current(notice["task_id"])
        result = detail["steps"][0]["result"]
        assert result["comment_id"] == "8" and result["url"].endswith("#reply8") and "只保留在" not in str(detail)
        assert "42" in detail["goal"] and result["author_uid"] == "200"
        reopened.execute("DELETE FROM creative_attention")
        reopened.execute("INSERT INTO goal_pending_comments(id,goal_id,revision,comment_id,author_uid) VALUES(?,?,?,?,?)",
                         tuple(original[key] for key in ("id", "goal_id", "revision", "comment_id", "author_uid")))
        events.consume()
        assert not reopened.all("SELECT * FROM goal_pending_comments") and not reopened.all("SELECT * FROM creative_attention")
        assert len(restored.workspace.runs(goal)) == 2
        assert not reopened.all("SELECT * FROM account_writes") and not reopened.all("SELECT * FROM drafts")
    finally:
        reopened.close()


@pytest.mark.parametrize("reason", ["replace", "disable", "account", "close"])
def test_queued_comment_event_respects_revocation(studio, reason):
    from tuber_studio.agent.goals.comment_events import CommentWatch
    app, tasks, goal = studio
    events = tasks.goal_events.comments
    grant = CommentWatch(resource="BV1d8pU6xEZX", root_id="42", epoch=events.get(goal)["epoch"], revision=0)
    state = events.configure(goal, grant)
    observe(tasks, 1)
    if reason == "replace":
        events.configure(goal, grant.model_copy(update={"revision": state["revision"], "root_id": "43"}))
    elif reason == "disable":
        events.disable(goal, state["revision"])
    elif reason == "close":
        tasks.workspace.close(goal, tasks.executable)
    else:
        app.state.browsing.discovery.remember_account("300")
        app.state.browsing.discovery.remember_account("100")
    tasks.goal_events.consume()
    assert not tasks.store.all("SELECT * FROM goal_pending_comments")
    assert not tasks.store.all("SELECT * FROM creative_attention")


async def test_comment_compound_condition_private_work_restart_and_revoke(studio, settings, monkeypatch):
    from tuber_studio.agent.goals.event_continuation import granted
    app, tasks, goal = studio
    monkeypatch.setenv("TUBER_ADMIN_TOKEN", "fixture-only")
    path = f"/api/v1/agent/tasks/{goal}/goal/comment-events"
    state = tasks.goal_events.comments.get(goal)
    config = {"resource": "BV1d8pU6xEZX", "root_id": "42", "epoch": state["epoch"],
              "revision": state["revision"], "author_uid": "200", "contains_all": ["资料", "实验"],
              "require_https_link": True, "after_reply": "整理原评论中的实验说明"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                 headers={"Authorization": "Bearer fixture-only"}) as owner:
        watch = (await owner.put(path, json=config)).raise_for_status().json()
        assert watch["contains_all"] == ["资料", "实验"] and watch["require_https_link"]
        assert (await owner.put(path, json=config)).status_code == 409
        observe(tasks, 1, uid="201", text="资料 实验 https://example.test")
        observe(tasks, 2, text="资料 实验")
        observe(tasks, 3, text="资料 https://example.test")
        tasks.goal_events.consume()
        assert len(tasks.workspace.runs(goal)) == 4
        assert all(r["status"] != "queued" for r in tasks.workspace.runs(goal))
        assert not tasks.store.all("SELECT * FROM creative_attention")
        observe(tasks, 4, text="资料 实验 https://example.test")
        observe(tasks, 5, text="资料 实验 https://example.test")
        tasks.goal_events.consume()
        tasks.goal_events.consume()
        queue, = [run for run in tasks.workspace.runs(goal) if run["status"] == "queued"]
        detail = tasks.current(queue["id"])
        assert granted(tasks.store, tasks.scope(), detail)
        assert any("资料 实验 https://example.test" in entry for entry in evidence_index(detail["steps"]).values())
        assert not tasks.store.all("SELECT * FROM account_writes")
        assert tasks.goal_events.comments.get(goal)["enabled"] is False
        assert not tasks.store.all("SELECT * FROM goal_pending_comments")
        # Real persisted receipt and original watch version survive a restart.
        tasks.store.close()
        reopened = Store(settings.runtime / "studio.sqlite3", [])
        try:
            restored = TaskRuntime(reopened, TaskIdentity(reopened, lambda: "whale", lambda: ["100", "whale", 1, None]), None)
            events = GoalEvents(restored)
            restored.validate_event_grant = events.continuation_granted
            assert restored.event_granted(restored.current(queue["id"]))
            events.comments.disable(goal, events.comments.get(goal)["revision"])
            assert not restored.event_granted(restored.current(queue["id"]))
            await restored._advance(restored.current(queue["id"]))
            assert restored.current(queue["id"])["status"] == "failed"
            assert not reopened.all("SELECT * FROM account_writes")
            assert not reopened.all("SELECT * FROM drafts")
        finally:
            reopened.close()


@pytest.mark.parametrize("reason", ["replace", "disable", "close"])
async def test_consumed_inbox_grant_revoked_before_private_work(studio, reason):
    app, tasks, goal = studio
    service = tasks.goal_events
    config = grant(tasks, goal).model_copy(update={"after_reply": "拟私有邮件"})
    service.configure(goal, config)
    incoming(app, 1)
    service.consume()
    _, run = tasks.workspace.runs(goal)
    assert run["status"] == "queued" and tasks.event_granted(tasks.current(run["id"]))
    original = tasks.validate_event_grant
    tasks.validate_event_grant = None
    assert not tasks.event_granted(tasks.current(run["id"]))
    tasks.validate_event_grant = original
    if reason == "replace":
        service.configure(goal, config.model_copy(update={"revision": service.get(goal)["revision"], "sender_uid": "300"}))
    elif reason == "disable":
        service.disable(goal, service.get(goal)["revision"])
    else:
        with pytest.raises(ValueError, match="先停止或完成"):
            tasks.workspace.close(goal, tasks.executable)
        task = tasks.current(run["id"])
        await tasks.control(task["id"], task["revision"], "cancel")
        tasks.workspace.close(goal, tasks.executable)
    assert not tasks.event_granted(tasks.current(run["id"]))
    if tasks.current(run["id"])["status"] != "cancelled":
        await tasks._advance(tasks.current(run["id"]))
    assert tasks.current(run["id"])["status"] in {"failed", "cancelled"}
    assert not tasks.store.all("SELECT * FROM dm_attempts")


async def test_comment_continuation_original_source_changed(studio):
    from tuber_studio.agent.goals.comment_events import CommentWatch
    app, tasks, goal = studio
    manager = tasks.goal_events.comments
    config = CommentWatch(resource="BV1d8pU6xEZX", root_id="42", epoch=manager.get(goal)["epoch"],
                          revision=0, after_reply="整理私有报告", contains_all=["材料"])
    manager.configure(goal, config)
    observe(tasks, 1, text="材料 原始内容")
    tasks.goal_events.consume()
    _, run = tasks.workspace.runs(goal)
    assert tasks.event_granted(tasks.current(run["id"]))
    observe(tasks, 1, text="修改内容", via="refresh")
    assert not tasks.event_granted(tasks.current(run["id"]))
    await tasks._advance(tasks.current(run["id"]))
    assert tasks.current(run["id"])["status"] == "failed"


@pytest.mark.parametrize("change", ["account", "switch_back", "role_revision"])
async def test_inbox_watch_view_never_prefills_an_old_execution_scope(studio, monkeypatch, change):
    from tuber_studio.agent.goals.comment_events import CommentWatch

    app, tasks, goal = studio
    monkeypatch.setenv("TUBER_ADMIN_TOKEN", "fixture-only")
    root = f"/api/v1/agent/tasks/{goal}/goal"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                 headers={"Authorization": "Bearer fixture-only"}) as client:
        old = grant(tasks, goal).model_copy(update={"after_reply": "old scoped private follow-up"})
        inbox = (await client.put(root + "/events", json=old.model_dump())).raise_for_status().json()
        assert inbox["enabled"] and inbox["sender_uid"] == "200"
        assert inbox["after_reply"] == old.after_reply and inbox["cursor"] is not None
        comments = (await client.get(root + "/comment-events")).raise_for_status().json()
        watch = CommentWatch(resource="BV1d8pU6xEZX", root_id="42", epoch=comments["epoch"],
                             revision=comments["revision"], after_reply="old scoped comment work")
        assert (await client.put(root + "/comment-events", json=watch.model_dump())).raise_for_status().json()["enabled"]
        if change in {"account", "switch_back"}:
            app.state.browsing.discovery.remember_account("300")
            if change == "switch_back":
                app.state.browsing.discovery.remember_account("100")
        else:
            tasks.store.replace_character(tasks.store.character() | {"name": "修订"})
        stale = (await client.get(root + "/events")).raise_for_status().json()
        other = (await client.get(root + "/comment-events")).raise_for_status().json()
        assert stale["epoch"] != inbox["epoch"] and not stale["enabled"] and not other["enabled"]
        assert other["after_reply"] is None and other["resource"] is None
        # Old records still belong to the same owner for historical inspection; the live form must be blank.
        assert tasks.current(goal) is not None
        historical = tasks.store.one("SELECT sender_uid,after_reply,cursor FROM goal_event_watches WHERE goal_id=?", (goal,))
        assert historical["sender_uid"] == "200" and historical["after_reply"] == old.after_reply
        assert (await client.put(root + "/events", json=old.model_dump() | {"revision": stale["revision"]})).status_code == 409
        assert stale["sender_uid"] is None and stale["after_reply"] is None and stale["cursor"] is None, stale
        new = EventGrant(source="bilibili_inbox", sender_uid="400", after_reply="new explicitly confirmed input",
                         epoch=stale["epoch"], revision=stale["revision"])
        accepted = (await client.put(root + "/events", json=new.model_dump())).raise_for_status().json()
        assert accepted["enabled"] and accepted["sender_uid"] == "400" and accepted["after_reply"] == new.after_reply
        assert not tasks.store.all("SELECT * FROM account_writes")


@pytest.mark.parametrize("event_kind", ["inbox", "comment"])
@pytest.mark.parametrize("outcome", ["complete", "history_revoke", "account_switch", "role_revision", "source_revoke", "delivery_revoke", "provider_failure_after_revoke",
                                     "chat_unlinked", "chat_old", "chat_clear", "chat_missing_anchor", "chat_switch"])
async def test_event_after_reply_can_compare_an_explicit_previous_edition(studio, monkeypatch, event_kind, outcome):
    from tuber_studio.agent.tasks.delegation import allowed_task_tools, visible_steps

    app, tasks, goal = studio
    monkeypatch.setenv("TUBER_ADMIN_TOKEN", "fixture-only")
    root = "/api/v1/agent/tasks"
    prior = str(uuid4())
    old_text = "旧方案：选择12秒静态开场，以实际观看证据核对，明确不做公开发布。"
    new_text = "新材料：实际片段只有8秒。"
    ref = {"task_id": prior, "task_revision": 1, "edition": 1}
    scope = tasks.scope()
    from_chat = outcome.startswith("chat_")
    grant_turn = str(uuid4())
    if outcome != "chat_unlinked":
        tasks.store.execute("INSERT INTO operator_chat_turns VALUES(?,?,?,?,?,?)", (
            goal, scope[1], scope[2], "到新材料后和上次方案对比",
            json.dumps({"card": {"type": "agent_task", "data": {"id": goal}}, "account_id": scope[0],
                        "owner_source": scope[-2], "conversation_id": "old-conversation" if from_chat else scope[1]}), 1,
        ))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                 headers={"Authorization": "Bearer fixture-only"}) as client:
        assert (await client.post(root, json={"request_id": prior, "goal": "原独立方案"})).status_code in {200, 201}
        with tasks.store.db as db:
            tasks.workspace.record_delivery(db, tasks.current(prior), old_text)
        original = (await client.get(f"{root}/{prior}/artifacts/1/1")).raise_for_status().json()
        assert original["body"] == old_text
        (await client.patch(f"{root}/{prior}/artifact", json={"task_revision": 1, "edition": 1,
                                                              "body": "另一个新版，不是已指定要比较的原方案。"})).raise_for_status()
        state_uri = f"{root}/{goal}/goal/" + ("events" if event_kind == "inbox" else "comment-events")
        state = (await client.get(state_uri)).raise_for_status().json()
        request = {"epoch": state["epoch"], "revision": state["revision"],
                   "after_reply": f"新材料到后，与旧方案 {prior} r1 v1 对比，私下告诉我。"}
        if event_kind == "inbox":
            request |= {"source": "bilibili_inbox", "sender_uid": "200"}
        else:
            request |= {"resource": "BV1d8pU6xEZX", "root_id": "42", "contains_all": ["新材料"]}
        # A task ID inside free text is not an artifact read grant.
        plain = (await client.put(state_uri, json=request)).raise_for_status().json()
        assert plain["prior_artifact"] is None
        request["revision"] = plain["revision"]
        assert (await client.put(state_uri, json=request | {"prior_artifact": ref | {"edition": 99}})).status_code == 409
        assert (await client.put(state_uri, json=request | {"prior_artifact": ref, "after_reply": None})).status_code == 422
        if from_chat:
            after = request["after_reply"]
            if event_kind == "inbox":
                message = f"长期目标 {goal}，等 UID 200 私信到后，{after}"
                arrangement = {"kind": "inbox", "sender_uid": "200"}
            else:
                message = f"长期目标 {goal}，等 BV1d8pU6xEZX 楼42 评论包含新材料，{after}"
                arrangement = {"kind": "comment", "resource": "BV1d8pU6xEZX", "root_id": "42", "comment_terms": ["新材料"]}
            sent = (await client.post("/api/v1/agent/chat", json={
                "request_id": grant_turn, "message": message,
                "intent": {"action": "watch_goal", "reference": goal,
                           "arrangement": arrangement | {"quote": message, "after_reply": after}},
            })).raise_for_status().json()
            assert "结果会回到这里" in sent["reply_text"] and "event_watch_origin" not in sent
            selected = (await client.get(state_uri)).raise_for_status().json()
        else:
            selected = (await client.put(state_uri, json=request | {"prior_artifact": ref})).raise_for_status().json()
        assert selected["enabled"] and selected["prior_artifact"] == ref and selected["prior_artifact_available"]
        assert old_text not in json.dumps(selected, ensure_ascii=False)
        tasks.goal_events.consume()
        assert len(tasks.workspace.runs(goal)) == 1
        if event_kind == "inbox":
            incoming(app, 37, body=new_text)
        else:
            observe(tasks, 37, text=new_text)
        tasks.goal_events.consume()
        tasks.goal_events.consume()
        _, run = tasks.workspace.runs(goal)
        assert run["status"] == "queued"
        queued = tasks.current(run["id"])
        if from_chat:
            assert queued["plan"]["event_grant"]["chat_origin"] == {
                "request_id": grant_turn, "goal_id": goal, "kind": event_kind, "revision": selected["revision"],
            }
        if outcome == "chat_clear":
            (await client.delete("/api/v1/agent/chat")).raise_for_status()
        elif outcome == "chat_missing_anchor":
            # A process interruption before the new Chat receipt lands cannot use the older task's turn.
            tasks.store.execute("DELETE FROM operator_chat_turns WHERE request_id=?", (grant_turn,))
            assert tasks.store.one("SELECT request_id FROM operator_chat_turns WHERE request_id=?", (goal,))
        assert set(allowed_task_tools(tasks, queued)) == {"delegate_text"}
        evidence = evidence_index(visible_steps(tasks, queued))
        old_id, = [key for key, text in evidence.items() if "选择12秒静态开场" in text]
        new_id, = [key for key, text in evidence.items() if new_text in text]
        assert old_id != new_id and "r1 v1" in evidence[old_id]
        assert not any("另一个新版" in text for text in evidence.values())
        assert old_text not in json.dumps(queued, ensure_ascii=False)
        assert not tasks.store.all("SELECT * FROM account_writes")

        async def revoke_history():
            path = "/api/v1/persona/daily-memory/preferences"
            settings = (await client.get(path)).raise_for_status().json()
            (await client.put(path, json={"scope": settings["scope"], "enabled": settings["enabled"],
                                         "history_enabled": False})).raise_for_status()
            updated = (await client.get(path)).raise_for_status().json()
            (await client.put(path, json={"scope": updated["scope"], "enabled": updated["enabled"],
                                         "history_enabled": True})).raise_for_status()

        if outcome not in {"complete", "delivery_revoke", "provider_failure_after_revoke", "chat_unlinked", "chat_old", "chat_clear", "chat_missing_anchor"}:
            if outcome == "history_revoke":
                await revoke_history()
            elif outcome in {"account_switch", "chat_switch"}:
                app.state.browsing.discovery.remember_account("300")
                assert (await client.get(state_uri)).json()["prior_artifact"] is None
            elif outcome == "role_revision":
                tasks.store.replace_character(tasks.store.character() | {"name": "修订"})
                assert (await client.get(state_uri)).json()["prior_artifact"] is None
            else:
                # The same source availability gate used by the existing private history.
                tasks.store.set(f"private_edition_memory:{prior}:1", [{"ids": [7], "stamp": "a" * 64}])
            assert not tasks.event_granted(tasks.current(run["id"]))
            assert not any(old_text in text for text in evidence_index(visible_steps(tasks, queued)).values())
            async def unexpected(**kwargs):
                pytest.fail("revoked prior edition must not reach inference")
            tasks.responses_client = lambda: unexpected
            await tasks._advance(tasks.current(run["id"]))
            assert tasks.current(run["id"])["status"] in {"failed", "cancelled"}
            assert not tasks.workspace.latest(run["id"])
            if outcome == "chat_switch":
                assert not tasks.store.all("SELECT 1 FROM operator_chat_turns WHERE json_extract(result,'$.task_delivery.task_id')=?", (run["id"],))
            return

        async def planner(*, input, tools, **kwargs):
            assert {tool["name"] for tool in tools} == {"delegate_text", "submit_materials", "ask_owner"}
            payload = json.loads(input[1]["content"])
            assert old_text in payload["saved_evidence"][old_id] and new_text in payload["saved_evidence"][new_id]
            if any(item.get("type") == "function_call_output" for item in input):
                call = FunctionCall("submit", "submit_materials", {
                    "items": [{"title": "对比", "rationale": "旧方案12秒，新材料8秒，尚差4秒。", "sources": [old_id, new_id]}],
                    "gaps": [],
                })
            else:
                call = FunctionCall("write", "delegate_text", {"objective": "比较两来源", "sources": [old_id, new_id]})
            return ResponseTurn("planner", (call,), "", {})

        async def write(request, args):
            sources = evidence_index(request.receipts)
            assert args.sources == [old_id, new_id]
            assert old_text in sources[old_id] and new_text in sources[new_id]
            return {"draft": "旧方案12秒，新材料8秒，尚差4秒。", "sources": args.sources, "response_id": "writer"}

        async def edit(task, evidence):
            if outcome in {"delivery_revoke", "provider_failure_after_revoke"}:
                await revoke_history()
                if outcome == "provider_failure_after_revoke":
                    raise RuntimeError("isolated failure after material revocation")
            return PrivateDelivery.model_validate(task["plan"]["candidate"])

        tasks.responses_client = lambda: planner
        tasks.tools["delegate_text"] = replace(tasks.tools["delegate_text"], run=write)
        tasks.edit_delivery = edit
        for _ in range(5):
            current = tasks.current(run["id"])
            if current["status"] in {"completed", "failed"}:
                break
            await tasks._advance(current)
        if outcome in {"delivery_revoke", "provider_failure_after_revoke"}:
            assert tasks.current(run["id"])["status"] == "failed"
            assert tasks.current(run["id"])["plan"]["event_grant"]["prior_artifact"]["task_id"] == prior
            assert not tasks.workspace.latest(run["id"])
            assert not tasks.store.all("SELECT * FROM account_writes")
            return
        assert tasks.current(run["id"])["status"] == "completed"
        assert tasks.store.get(f"edition_event_reference:{run['id']}:1")["task_id"] == prior
        result = (await client.get(f"{root}/{run['id']}/artifacts/1/1")).raise_for_status().json()
        assert "旧方案12秒，新材料8秒" in result["body"]
        turns = (await client.get("/api/v1/agent/chat")).raise_for_status().json()["turns"]
        deliveries = tasks.store.all("SELECT result FROM operator_chat_turns WHERE json_extract(result,'$.task_delivery.task_id')=?", (run["id"],))
        if outcome in {"chat_clear", "chat_missing_anchor"}:
            assert not deliveries and not [turn for turn in turns if turn.get("task_delivery")]
            return
        recorded, = deliveries
        assert json.loads(recorded["result"])["conversation_id"] == scope[1]
        delivered, = [turn for turn in turns if turn.get("task_delivery")]
        assert delivered["task_delivery"]["task_id"] == run["id"]
        assert "旧方案12秒，新材料8秒" in delivered["reply_text"]
        await revoke_history()
        assert (await client.get(f"{root}/{run['id']}/artifacts/1/1")).status_code == 404
        detail = (await client.get(f"{root}/{run['id']}")).raise_for_status().json()
        assert old_text not in json.dumps(detail, ensure_ascii=False)
        assert [step["tool"] for step in detail["steps"]] == [("comment_received" if event_kind == "comment" else "inbox_received")]
        refreshed = (await client.get("/api/v1/agent/chat")).raise_for_status().json()["turns"]
        recalled, = [turn for turn in refreshed if turn.get("task_delivery")]
        assert "旧方案12秒，新材料8秒" not in recalled["reply_text"]
        assert not recalled["card"]["data"]["artifact_download"]
        assert not tasks.store.all("SELECT * FROM account_writes")

@pytest.mark.parametrize("event_kind", ["inbox", "comment"])
async def test_event_prior_artifact_cannot_grant_an_unreadable_edition(studio, monkeypatch, event_kind):
    app, tasks, goal = studio
    monkeypatch.setenv("TUBER_ADMIN_TOKEN", "fixture-only")
    root = "/api/v1/agent/tasks"
    prior = str(uuid4())
    foreign_text = "不属于当前读者的成果"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                 headers={"Authorization": "Bearer fixture-only"}) as client:
        (await client.post(root, json={"request_id": prior, "goal": "旧成果"})).raise_for_status()
        with tasks.store.db as db:
            tasks.workspace.record_delivery(db, tasks.current(prior), foreign_text)
            db.execute("UPDATE agent_tasks SET scope='[]' WHERE id=?", (prior,))
        assert (await client.get(f"{root}/{prior}/artifacts/1/1")).status_code == 404
        path = f"{root}/{goal}/goal/" + ("events" if event_kind == "inbox" else "comment-events")
        state = (await client.get(path)).raise_for_status().json()
        request = {"epoch": state["epoch"], "revision": state["revision"], "after_reply": "对照原方案",
                   "prior_artifact": {"task_id": prior, "task_revision": 1, "edition": 1}}
        if event_kind == "inbox":
            request |= {"source": "bilibili_inbox", "sender_uid": "200"}
        else:
            request |= {"resource": "BV1d8pU6xEZX", "root_id": "42"}
        assert (await client.put(path, json=request)).status_code == 409
        latest = (await client.get(path)).raise_for_status().json()
        assert not latest["enabled"] and latest["prior_artifact"] is None and latest["revision"] == state["revision"]
        assert not tasks.store.all("SELECT * FROM account_writes")

@pytest.mark.parametrize("mode", ["typed", "opened", "missing", "mismatch", "only_source",
                                  "unrelated_open", "wrong_open_quote", "wrong_open_incoming", "excluded_open",
                                  "excluded_typed", "excluded_typed_excerpt", "excluded_open_excerpt", "private_typed"])
async def test_real_chat_watch_arrangement_binds_only_owner_selected_artifact(studio, monkeypatch, mode):
    app, tasks, goal = studio
    monkeypatch.setenv("TUBER_ADMIN_TOKEN", "fixture-only")
    prior = str(uuid4())
    root = "/api/v1/agent/tasks"
    ref = {"task_id": prior, "task_revision": 1, "edition": 1}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                 headers={"Authorization": "Bearer fixture-only"}) as client:
        (await client.post(root, json={"request_id": prior, "goal": "旧独立研究"})).raise_for_status()
        with tasks.store.db as db:
            tasks.workspace.record_delivery(db, tasks.current(prior), "已核验的旧方案。")
        (await client.patch(f"{root}/{prior}/artifact", json={"task_revision": 1, "edition": 1,
                                                              "body": "更新版"})).raise_for_status()
        if mode in {"typed", "mismatch", "only_source"}:
            after = f"和旧方案 {prior} r1 v1 对照"
        elif mode == "private_typed":
            after = f"和旧方案 {prior} r1 v1 对照，不要公开发送"
        elif mode in {"excluded_typed", "excluded_typed_excerpt"}:
            after = f"不要用旧方案 {prior} r1 v1，只总结来信"
        elif mode in {"unrelated_open", "wrong_open_quote"}:
            after = "把来信总结一下"
        elif mode == "wrong_open_incoming":
            after = "打开这封来信总结一下"
        elif mode == "excluded_open":
            after = "不要使用这份已打开的旧方案"
        elif mode == "excluded_open_excerpt":
            after = "不要用这份已打开的旧方案，只总结来信"
        else:
            after = "和这份已打开的旧方案对照"
        message = f"长期目标 {goal}，等 UID 200 私信到后，{after}，私下告诉我。"
        if mode == "excluded_typed_excerpt":
            after = after.removeprefix("不要用")
        elif mode == "excluded_open_excerpt":
            after = after.removeprefix("不要用")
        if mode == "only_source":
            message = f"等 UID 200 私信到后，{after}，私下告诉我。"
        arrangement = {"kind": "inbox", "quote": message, "sender_uid": "200", "after_reply": after}
        options = {}
        if mode not in {"typed", "only_source", "unrelated_open", "excluded_typed", "excluded_typed_excerpt", "private_typed"}:
            arrangement["opened_artifact_quote"] = "这份已打开的旧方案" if mode == "excluded_open_excerpt" else after
        if mode in {"opened", "mismatch", "unrelated_open", "wrong_open_quote", "wrong_open_incoming", "excluded_open", "excluded_open_excerpt"}:
            options["opened_artifact"] = ref | {"edition": 2 if mode == "mismatch" else 1}
        route_args = {"action": "watch_goal", "reference": prior if mode == "only_source" else goal,
                      "arrangement": arrangement}
        if mode in {"opened", "unrelated_open", "wrong_open_quote", "wrong_open_incoming", "excluded_open",
                    "excluded_typed", "excluded_typed_excerpt", "excluded_open_excerpt", "private_typed"}:
            # Actual natural-language entry and routing contract; only the provider output is recorded/isolated.
            calls = []
            async def router(*, input, tools, **kwargs):
                calls.append("route")
                assert json.loads(input[-1]["content"])["message"] == message
                direct = next(t for t in tools if t["name"] == "direct_action")
                assert "watch_goal" in direct["parameters"]["properties"]["action"]["enum"]
                return ResponseTurn("router", (FunctionCall("route", "direct_action", route_args),), "", {})
            monkeypatch.setattr(app.state.runtime.llm, "uses_model_card", True, raising=False)
            monkeypatch.setattr(tasks, "responses_client", lambda: router)
        else:
            options["intent"] = route_args
            calls = None
        sent = (await client.post("/api/v1/agent/chat", json={
            "request_id": str(uuid4()), "message": message, **options,
        })).raise_for_status().json()
        if calls is not None:
            assert calls == ["route"]
        state = (await client.get(f"{root}/{goal}/goal/events")).raise_for_status().json()
        if mode in {"typed", "opened", "private_typed"}:
            assert state["enabled"] and state["prior_artifact"] == ref
            assert "r1 v1" in sent["reply_text"]
        elif mode in {"unrelated_open", "excluded_typed"}:
            assert state["enabled"] and state["prior_artifact"] is None
            assert "对比材料固定" not in sent["reply_text"]
            incoming(app, 72, body="只需总结此封来信")
            tasks.goal_events.consume()
            _, run = tasks.workspace.runs(goal)
            task = tasks.current(run["id"])
            assert task["plan"]["event_grant"].get("prior_artifact") is None
            from tuber_studio.agent.tasks.delegation import visible_steps
            material = evidence_index(visible_steps(tasks, task))
            assert any("只需总结此封来信" in text for text in material.values())
            assert all("已核验的旧方案" not in text for text in material.values())
            assert not tasks.store.all("SELECT * FROM account_writes")
            return
        else:
            assert not state["enabled"] and state["prior_artifact"] is None
            if mode == "only_source":
                assert tasks.workspace.goal(prior) is None
            else:
                assert "成果" in sent["reply_text"]
        assert len(tasks.workspace.runs(goal)) == 1
        assert not tasks.store.all("SELECT * FROM account_writes")


@pytest.mark.parametrize("event_kind", ["inbox", "comment"])
async def test_plain_chat_watch_reauthorization_uses_new_grant_turn(studio, monkeypatch, event_kind):
    app, tasks, goal = studio
    monkeypatch.setenv("TUBER_ADMIN_TOKEN", "fixture-only")
    path = f"/api/v1/agent/tasks/{goal}/goal/" + ("events" if event_kind == "inbox" else "comment-events")
    if event_kind == "inbox":
        message = f"长期目标 {goal}，等 UID 200 私信到后通知我。"
        arrangement = {"kind": "inbox", "sender_uid": "200"}
    else:
        message = f"长期目标 {goal}，关注 BV1d8pU6xEZX 楼42 评论。"
        arrangement = {"kind": "comment", "resource": "BV1d8pU6xEZX", "root_id": "42"}
    old_turn, new_turn = str(uuid4()), str(uuid4())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                 headers={"Authorization": "Bearer fixture-only"}) as client:
        revisions = []
        for turn in (old_turn, new_turn):
            result = (await client.post("/api/v1/agent/chat", json={
                "request_id": turn, "message": message,
                "intent": {"action": "watch_goal", "reference": goal,
                           "arrangement": arrangement | {"quote": message}},
            })).raise_for_status().json()
            assert result["card"]["type"] == "agent_task" and "event_watch_origin" not in result
            state = (await client.get(path)).raise_for_status().json()
            assert state["enabled"] and not state["after_reply"]
            revisions.append(state["revision"])
            if turn == old_turn:  # Pending arrivals must survive an unchanged grant's new delivery anchor.
                if event_kind == "inbox":
                    incoming(app, 71)
                else:
                    observe(tasks, 71)
        assert revisions[1] == revisions[0]
        table = "goal_event_watches" if event_kind == "inbox" else "goal_comment_watches"
        assert tasks.store.one(f"SELECT chat_origin FROM {table} WHERE goal_id=?", (goal,))["chat_origin"] == new_turn
        tasks.goal_events.consume()
        tasks.goal_events.consume()
        _, run = tasks.workspace.runs(goal)
        assert run["status"] == "completed"
        turns = (await client.get("/api/v1/agent/chat")).raise_for_status().json()["turns"]
        delivered, = [t for t in turns if t.get("task_delivery")]
        assert delivered["task_delivery"]["task_id"] == run["id"]
        assert not tasks.store.all("SELECT * FROM account_writes")


@pytest.mark.parametrize("phase", ["before_consume", "after_enqueue"])
async def test_native_comment_withdrawal_fences_event_claim_over_real_tcp(studio, monkeypatch, phase):
    import socket

    import uvicorn

    from tuber_studio.core.comment_lifecycle import remember_withdrawal
    app, tasks, goal = studio
    monkeypatch.setenv("TUBER_ADMIN_TOKEN", "fixture-only")
    resource, root = "BV1d8pU6xEZX", "42"
    manager = tasks.goal_events.comments
    state = manager.get(goal)
    config = {"resource": resource, "root_id": root, "epoch": state["epoch"], "revision": state["revision"],
              "contains_all": ["材料"], "after_reply": "整理私有报告"}
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        base = f"http://127.0.0.1:{listener.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="error", lifespan="off",
                                               timeout_graceful_shutdown=2))
        serving = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with asyncio.timeout(10):
                while not server.started:
                    if serving.done():
                        serving.result()
                    await asyncio.sleep(.05)
            async with httpx.AsyncClient(base_url=base, headers={"Authorization": "Bearer fixture-only"}) as owner:
                url = f"/api/v1/agent/tasks/{goal}/goal/comment-events"
                assert (await owner.put(url, json=config)).raise_for_status().json()["enabled"]
                observe(tasks, 1, text="材料 原始内容")
                if phase == "after_enqueue":
                    tasks.goal_events.consume()
                    run, = [r for r in tasks.workspace.runs(goal) if r["status"] == "queued"]
                    assert tasks.event_granted(tasks.current(run["id"]))
                    # Different accounts, resources and native IDs remain isolated.
                    remember_withdrawal(tasks.store, "101", resource, root, "1")
                    remember_withdrawal(tasks.store, "100", "BV1other0000", root, "1")
                    remember_withdrawal(tasks.store, "100", resource, root, "77")
                    assert tasks.event_granted(tasks.current(run["id"]))
                remember_withdrawal(tasks.store, "100", resource, root, "1")
                if phase == "before_consume":
                    tasks.goal_events.consume()
                    assert not [r for r in tasks.workspace.runs(goal) if r["status"] == "queued"]
                    assert (await owner.get(url)).raise_for_status().json()["enabled"]
                    observe(tasks, 2, text="材料 新的有效内容")
                    tasks.goal_events.consume()
                    next_run, = [r for r in tasks.workspace.runs(goal) if r["status"] == "queued"]
                    assert tasks.event_granted(tasks.current(next_run["id"]))
                else:
                    assert not tasks.event_granted(tasks.current(run["id"]))
                    await tasks._advance(tasks.current(run["id"]))
                    assert tasks.current(run["id"])["status"] == "failed"
                    assert tasks.workspace.latest(run["id"]) is None
                assert tasks.store.one("SELECT text FROM browsing_comment_timeline WHERE comment_id='1'")["text"] == "材料 原始内容"
                assert not tasks.store.all("SELECT * FROM account_writes")
        finally:
            server.should_exit = True
            await serving


async def test_native_root_withdrawal_rejects_new_watch_and_invalidates_existing_pending(studio):
    from fastapi import HTTPException

    from tuber_studio.agent.goals.comment_events import CommentWatch
    from tuber_studio.core.comment_lifecycle import remember_withdrawal
    app, tasks, goal = studio
    manager = tasks.goal_events.comments
    state = manager.get(goal)
    cfg = CommentWatch(resource="BV1d8pU6xEZX", root_id="42", epoch=state["epoch"], revision=state["revision"],
                       after_reply="整理私有报告")
    manager.configure(goal, cfg)
    observe(tasks, 1, text="材料")
    remember_withdrawal(tasks.store, "100", cfg.resource, cfg.root_id, cfg.root_id)
    tasks.goal_events.consume()
    assert not [r for r in tasks.workspace.runs(goal) if r["status"] == "queued"]
    with pytest.raises(HTTPException) as caught:
        manager.configure(goal, cfg.model_copy(update={"revision": manager.get(goal)["revision"]}))
    assert caught.value.status_code == 409


@pytest.mark.parametrize("phase", ["planner", "editor"])
async def test_native_comment_withdrawal_during_private_work_never_delivers_late_result(studio, phase, monkeypatch):
    from tuber_studio.agent.goals.comment_events import CommentWatch
    from tuber_studio.core.comment_lifecycle import remember_withdrawal
    app, tasks, goal = studio
    monkeypatch.setenv("TUBER_ADMIN_TOKEN", "fixture-only")
    scope = tasks.scope()
    tasks.store.execute("INSERT INTO operator_chat_turns VALUES(?,?,?,?,?,?)", (
        goal, scope[1], scope[2], "收到材料整理私有结果",
        json.dumps({"card": {"type": "agent_task", "data": {"id": goal}}, "account_id": scope[0],
                    "owner_source": scope[-2], "conversation_id": scope[1]}), 1,
    ))
    manager = tasks.goal_events.comments
    state = manager.get(goal)
    manager.configure(goal, CommentWatch(resource="BV1d8pU6xEZX", root_id="42", epoch=state["epoch"],
                                         revision=state["revision"], after_reply="整理私有报告"))
    observe(tasks, 1, text="原始有效实验材料")
    tasks.goal_events.consume()
    queued, = [r for r in tasks.workspace.runs(goal) if r["status"] == "queued"]
    assert tasks.event_granted(tasks.current(queued["id"]))
    entered, release = asyncio.Event(), asyncio.Event()
    async def pause():
        entered.set()
        await release.wait()
    async def planner(*, input, tools, **kwargs):
        payload = json.loads(input[1]["content"])
        source, = [key for key, content in payload["saved_evidence"].items() if "原始有效实验材料" in content]
        output = next((item for item in input if item.get("type") == "function_call_output"), None)
        if output:
            call = FunctionCall("submit", "submit_materials", {"items": [{"title": "不可交付的晚到结果",
                "rationale": "原材料已实际读取", "sources": [source]}], "gaps": []})
        else:
            if phase == "planner":
                await pause()
            call = FunctionCall("write", "delegate_text", {"objective": "整理材料", "sources": [source]})
        return ResponseTurn("planner", (call,), "", {})
    writes = []
    async def write(request, args):
        writes.append(args.sources)
        return {"draft": "不可交付的晚到结果", "sources": args.sources, "response_id": "writer"}
    async def edit(task, evidence):
        if phase == "editor":
            await pause()
        return PrivateDelivery.model_validate(task["plan"]["candidate"])
    tasks.responses_client = lambda: planner
    tasks.tools["delegate_text"] = replace(tasks.tools["delegate_text"], run=write)
    tasks.edit_delivery = edit
    async def worker():
        for _ in range(6):
            task = tasks.current(queued["id"])
            if task["status"] in {"completed", "failed"}:
                return
            await tasks._advance(task)
    running = asyncio.create_task(worker())
    try:
        await asyncio.wait_for(entered.wait(), 5)
        remember_withdrawal(tasks.store, "100", "BV1d8pU6xEZX", "42", "1")
    finally:
        release.set()
        await running
    result = tasks.current(queued["id"])
    assert result["status"] == "failed" and tasks.workspace.latest(queued["id"]) is None
    assert not tasks.event_granted(result)
    assert len(writes) == (1 if phase == "editor" else 0)
    assert not tasks.store.all("SELECT * FROM account_writes")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                 headers={"Authorization": "Bearer fixture-only"}) as owner:
        turns = (await owner.get("/api/v1/agent/chat")).raise_for_status().json()["turns"]
        assert not any("不可交付的晚到结果" in turn.get("reply_text", "") for turn in turns)
