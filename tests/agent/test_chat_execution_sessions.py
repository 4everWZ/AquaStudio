"""Independent foreground executions and origin-bound private Reply."""

import asyncio
import json
from uuid import uuid4

import pytest
from fastapi import HTTPException

from tests.support.agent_helpers import CHAT, turn
from tests.support.agent_helpers import studio as studio
from tuber_studio.agent.chat import router as turn_router
from tuber_studio.agent.chat.executions import ChatExecutions, submission
from tuber_studio.agent.chat.models import ChatIntent, ChatTurn


async def test_slow_foreground_does_not_block_unrelated_message(studio, monkeypatch):
    rt, client = studio
    entered = asyncio.Event()
    release = asyncio.Event()
    a, b = str(uuid4()), str(uuid4())

    async def route(ctx, char, account, request_id, data, *args, **kwargs):
        if data.message == "A":
            entered.set()
            await release.wait()
        intent = ChatIntent(action="chat")
        intent._identity_reply = True
        intent._reply_markdown = data.message + " answered"
        return intent

    monkeypatch.setattr(turn_router, "route_chat_turn", route)
    first = asyncio.create_task(turn(client, "A", request_id=a))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        second = await asyncio.wait_for(turn(client, "B", request_id=b), 1)
        assert second["reply_text"] == "B answered"
        history = (await client.get(CHAT)).json()["turns"]
        assert [item["request_id"] for item in history] == [a, b]
    finally:
        release.set()
        await first

async def test_reply_selects_original_and_new_execution(studio, monkeypatch):
    rt, client = studio
    captures = {}

    async def route(ctx, char, account, request_id, data, *args, **kwargs):
        captures[request_id] = kwargs.get("history", [])
        intent = ChatIntent(action="chat")
        intent._identity_reply = True
        intent._reply_markdown = "原始两项：鲸鱼、海豹" if data.message == "A" else "完成：" + data.message
        return intent

    monkeypatch.setattr(turn_router, "route_chat_turn", route)
    a, b = str(uuid4()), str(uuid4())
    await turn(client, "A", request_id=a)
    for _ in range(6):
        await turn(client, "无关话题")
    response = await turn(client, "展开第二项", request_id=b, reply_to_message_id="assistant:" + a)
    assert response["request_id"] == b
    assert response["reply_anchor"] == {"message_id": "assistant:" + a, "text": "原始两项：鲸鱼、海豹"}
    assert captures[b] == [{"role": "user", "content": "A"}, {"role": "assistant", "content": "原始两项：鲸鱼、海豹"}]
    assert (await client.get(f"{CHAT}/turns/{b}")).json()["reply_anchor"] == response["reply_anchor"]
    assert not rt.tasks.current(b)
    # Same anchor and payload idempotently return exactly the same execution.
    assert (await turn(client, "展开第二项", request_id=b, reply_to_message_id="assistant:" + a))["request_id"] == b
    bad = await client.post(CHAT, json={"request_id": b, "message": "展开第二项", "reply_to_message_id": a})
    assert bad.status_code == 409
    await client.delete(CHAT)
    bad = await client.post(CHAT, json={"request_id": str(uuid4()), "message": "继续", "reply_to_message_id": "assistant:" + a})
    assert bad.status_code == 404


async def test_cancel_and_retry_only_the_selected_execution(studio, monkeypatch):
    rt, client = studio
    started = {value: asyncio.Event() for value in ("A", "B")}
    release_a = asyncio.Event()
    release_b = asyncio.Event()
    a, b = str(uuid4()), str(uuid4())
    counts = {"A": 0, "B": 0}

    async def route(ctx, char, account, request_id, data, *args, **kwargs):
        counts[data.message] += 1
        started[data.message].set()
        await (release_a if data.message == "A" else release_b).wait()
        intent = ChatIntent(action="chat")
        intent._identity_reply = True
        intent._reply_markdown = data.message
        return intent

    monkeypatch.setattr(turn_router, "route_chat_turn", route)
    first = asyncio.create_task(turn(client, "A", request_id=a))
    second = asyncio.create_task(turn(client, "B", request_id=b))
    try:
        await asyncio.wait_for(asyncio.gather(*(event.wait() for event in started.values())), 3)
        pending = (await client.get(CHAT)).json()["turns"]
        assert [(item["request_id"],item["execution"]["status"]) for item in pending] == [(a,"running"),(b,"running")]
        assert (await turn(client,"B",request_id=b))["execution"]["status"] == "running"
        assert (await client.post(f"{CHAT}/turns/{b}/stop-generation")).json()["stopping"]
        await asyncio.wait_for(second, 2)
        assert not first.done()
        assert (await turn(client, "B", request_id=b))["execution"]["status"] == "cancelled"
        release_a.set()
        assert (await asyncio.wait_for(first,2))["reply_text"] == "A"
        assert counts == {"A": 1, "B": 1}
        assert [(item["request_id"], item["execution"]["status"]) for item in (await client.get(CHAT)).json()["turns"]] == [
            (a,"completed"),(b,"cancelled"),
        ]
    finally:
        release_a.set()
        release_b.set()
        await asyncio.gather(first, second, return_exceptions=True)

async def test_recovery_distinguishes_safe_retry_from_started_dispatch(studio, monkeypatch):
    rt, client = studio
    seen = []

    async def route(ctx, char, account, request_id, data, *args, **kwargs):
        seen.append(ctx)
        reply = ChatIntent(action="chat")
        reply._identity_reply = True
        reply._reply_markdown = data.message
        return reply

    monkeypatch.setattr(turn_router, "route_chat_turn", route)
    await turn(client, "已经完成")
    ctx = seen[0]
    ledger = ChatExecutions(ctx)
    a, b = str(uuid4()), str(uuid4())
    for identity, message, status in [(a, "正常中断", "running"), (b, "提交阶段中断", "dispatching")]:
        ledger.admit(ChatTurn(request_id=identity, message=message), None, ctx.runtime.character,
                     ctx.conversation(ctx.runtime.character))
        ledger.mark(identity, status)
    ChatExecutions(ctx)  # startup recovers the durable execution records after a lost process
    turns = {item["request_id"]: item for item in (await client.get(CHAT)).json()["turns"]}
    assert turns[a]["execution"]["retryable"] is True
    assert turns[b]["execution"]["retryable"] is False
    assert (await turn(client, "正常中断", request_id=a))["execution"]["status"] == "completed"
    assert (await turn(client, "提交阶段中断", request_id=b))["execution"]["status"] == "failed"
    assert len(seen) == 2


async def test_withdrawn_anchor_hides_derived_answer_and_cannot_be_replied_to(studio, monkeypatch):
    rt, client = studio

    async def route(*args, **kwargs):
        reply = ChatIntent(action="chat")
        reply._identity_reply = True
        reply._reply_markdown = "私有参考内容"
        return reply

    monkeypatch.setattr(turn_router, "route_chat_turn", route)
    a, b = str(uuid4()), str(uuid4())
    await turn(client, "A", request_id=a)
    await turn(client, "引用A", request_id=b, reply_to_message_id="assistant:" + a)
    original = rt.daily_memory.history_turn_available
    monkeypatch.setattr(rt.daily_memory, "history_turn_available", lambda scope,key,owner:
                        False if key == "turn:" + a else original(scope,key,owner))
    result = (await client.get(f"{CHAT}/turns/{b}")).json()
    assert result["reply_anchor"]["unavailable"] and "私有参考内容" not in result["reply_text"]
    bad = await client.post(CHAT, json={"request_id": str(uuid4()), "message": "引用B", "reply_to_message_id": "assistant:" + b})
    assert bad.status_code == 409

async def test_retry_uses_original_history_sources_not_late_completions(studio, monkeypatch):
    rt, client = studio
    ctxs = []
    captured = {}

    async def route(ctx, char, account, request_id, data, *args, **kwargs):
        ctxs.append(ctx)
        captured[data.message] = kwargs.get("history", [])
        intent = ChatIntent(action="chat")
        intent._identity_reply = True
        intent._reply_markdown = data.message + " replied"
        return intent

    async def unused_provider(*args, **kwargs):
        raise AssertionError("the deterministic route returns its direct reply")

    monkeypatch.setattr(turn_router, "route_chat_turn", route)
    monkeypatch.setattr(rt.chat_llm, "generate_text_stream", unused_provider, raising=False)

    async def completed(message):
        identity = str(uuid4())
        await turn(client, message, request_id=identity)
        row = rt.store.one("SELECT result FROM operator_chat_turns WHERE request_id=?", (identity,))
        # Fixture creates the same eligible semantic history flags as a normal model reply.
        result = json.loads(row["result"]) | {"assistant_context": True, "private": True}
        rt.store.execute("UPDATE operator_chat_turns SET result=? WHERE request_id=?", (json.dumps(result), identity))
        return identity

    prior = await completed("旧内容")
    ctx = ctxs[0]
    execution = ChatExecutions(ctx)
    a = str(uuid4())
    execution.admit(ChatTurn(request_id=a, message="原来这条"), None, ctx.runtime.character,
                    ctx.conversation(ctx.runtime.character))
    execution.mark(a, "running")
    execution.history_sources(a, ["turn:" + prior])
    await completed("后来答复")
    ChatExecutions(ctx)
    await turn(client, "原来这条", request_id=a)
    assert [item["content"] for item in captured["原来这条"]] == ["旧内容", "旧内容 replied"]


async def test_pending_execution_cannot_be_read_stopped_or_replied_to_from_another_account(studio, monkeypatch):
    rt, client = studio
    entered, release = asyncio.Event(), asyncio.Event()
    a = str(uuid4())
    rt.browsing.discovery.remember_account("100")

    async def route(*args, **kwargs):
        entered.set()
        await release.wait()
        result = ChatIntent(action="chat")
        result._identity_reply = True
        result._reply_markdown = "done"
        return result

    monkeypatch.setattr(turn_router, "route_chat_turn", route)
    first = asyncio.create_task(turn(client, "A", request_id=a))
    try:
        await asyncio.wait_for(entered.wait(), 3)
        rt.browsing.discovery.remember_account("200")
        assert (await client.get(f"{CHAT}/turns/{a}")).status_code == 404
        assert not (await client.post(f"{CHAT}/turns/{a}/stop-generation")).json()["stopping"]
        assert not (await client.get(CHAT)).json()["turns"]
        bad = await client.post(CHAT, json={"request_id": str(uuid4()), "message": "继续", "reply_to_message_id": a})
        assert bad.status_code == 404
    finally:
        rt.browsing.discovery.remember_account("100")
        release.set()
        assert (await first)["reply_text"] == "done"


@pytest.mark.parametrize("kind", ["anchor", "video", "intent"])
async def test_failed_execution_refresh_returns_exact_authorized_user_submission(studio, monkeypatch, kind):
    rt, client = studio
    rt.browsing.discovery.remember_account("100")
    a, b = str(uuid4()), str(uuid4())
    attempts = []

    async def route(ctx, char, account, request_id, data, *args, **kwargs):
        reply = ChatIntent(action="chat")
        reply._identity_reply = True
        if request_id == a:
            reply._reply_markdown = "原始答案"
            return reply
        attempts.append((request_id, submission(data), kwargs.get("history", [])))
        if len(attempts) == 1:
            raise HTTPException(503, "controlled temporary failure")
        reply._reply_markdown = "已恢复"
        return reply

    monkeypatch.setattr(turn_router, "route_chat_turn", route)
    completed = await turn(client, "A", request_id=a)
    assert "submission" not in completed
    fields = {"anchor": {"reply_to_message_id": "assistant:" + a},
              "video": {"video_selection": {"bvid": "BV1234567890", "ranges": [{"part": 1, "start": 2.0, "end": 6.0}]}},
              "intent": {"intent": {"action": "chat", "topic": "原有主题", "reference": "原有引用"}}}[kind]
    payload = {"request_id": b, "message": "继续", **fields}
    assert (await client.post(CHAT, json=payload)).status_code == 503
    refreshed = {item["request_id"]:item for item in (await client.get(CHAT)).json()["turns"]}[b]
    assert refreshed["execution"]["status"] == "failed" and refreshed["execution"]["retryable"] is True
    assert refreshed["submission"] == submission(ChatTurn.model_validate(payload))
    assert (await client.get(f"{CHAT}/turns/{b}")).json()["submission"] == refreshed["submission"]
    assert (await client.get(f"{CHAT}/turns/{b}", headers={"Authorization":"Bearer bad-token"})).status_code in {401,403}
    rt.browsing.discovery.remember_account("200")
    assert (await client.get(f"{CHAT}/turns/{b}")).status_code == 404
    assert b not in {item["request_id"] for item in (await client.get(CHAT)).json()["turns"]}
    assert (await client.post(CHAT,json=payload)).status_code == 409
    rt.browsing.discovery.remember_account("100")
    assert (await client.post(CHAT,json={"request_id":b,"message":"继续"})).status_code == 409
    if kind == "anchor":
        assert refreshed["reply_anchor"]["message_id"] == "assistant:"+a
        availability = rt.daily_memory.history_turn_available
        monkeypatch.setattr(rt.daily_memory,"history_turn_available",lambda scope,key,owner:
                            False if key=="turn:"+a else availability(scope,key,owner))
        withheld = (await client.get(f"{CHAT}/turns/{b}")).json()
        assert withheld["reply_anchor"]["unavailable"] and withheld["execution"]["retryable"] is False
        assert "submission" not in withheld
        assert (await client.post(CHAT,json=payload)).status_code == 409 and len(attempts)==1
        monkeypatch.setattr(rt.daily_memory,"history_turn_available",availability)
    restored = await turn(client, refreshed["message"], request_id=b, **refreshed["submission"])
    assert restored["execution"]["status"] == "completed" and restored["request_id"] == b
    assert restored["reply_text"] == "已恢复" and "submission" not in restored
    assert attempts[0] == attempts[1]
    if kind == "anchor":
        assert restored["reply_anchor"] == refreshed["reply_anchor"]


async def test_topic_paths_resume_after_idle_and_rebuild_without_siblings(studio, monkeypatch):
    rt, client = studio
    rt.browsing.discovery.remember_account("100")
    seen = {}

    async def route(ctx, char, account, request_id, data, *args, **kwargs):
        seen[data.message] = kwargs["history"]
        result = ChatIntent(action="chat")
        result._identity_reply = True
        result._reply_markdown = data.message + " replied"
        return result

    monkeypatch.setattr(turn_router, "route_chat_turn", route)
    a = await turn(client, "根对话")
    b = await turn(client, "剪辑方案", reply_to_message_id=a["assistant_message_id"])
    sibling = await turn(client, "独立脚本", reply_to_message_id=a["assistant_message_id"])
    await turn(client, "其他安排")
    # Simulate cold messages from the previous day.
    rt.store.execute("UPDATE operator_chat_turns SET created_at = created_at - 86400")
    c = await turn(client, "第二镜头", reply_to_message_id=b["assistant_message_id"], stream=True)
    assert c["topic"]["id"] == a["request_id"] and c["topic"]["depth"] == 2
    assert [item["content"] for item in seen["第二镜头"]] == ["根对话", "根对话 replied", "剪辑方案", "剪辑方案 replied"]
    path = f"{CHAT}/turns/{c['request_id']}/topic"
    messages = (await client.get(path)).raise_for_status().json()["messages"]
    assert [item["text"] for item in messages] == [item["content"] for item in seen["第二镜头"]] + ["第二镜头", "第二镜头 replied"]
    assert "独立脚本" not in str(messages)
    # Selecting a user's own text should not include the old answer or its ancestors.
    await turn(client, "只引用一句", reply_to_message_id=b["message_id"])
    assert seen["只引用一句"] == [{"role": "user", "content": "剪辑方案"}]
    row = rt.store.one("SELECT result FROM operator_chat_turns WHERE request_id=?", (c["request_id"],))
    assert "剪辑方案" not in row["result"]
    # Do not serve a projection assembled from a different edition of otherwise visible messages.
    sql = "UPDATE operator_chat_turns SET result=? WHERE request_id=?"
    stale = json.loads(row["result"])
    stale["topic"]["revision"] = "outdated"
    rt.store.execute(sql, (json.dumps(stale), c["request_id"]))
    assert (await client.get(path)).status_code == 409
    rt.store.execute(sql, (row["result"], c["request_id"]))
    rt.browsing.discovery.remember_account("200")
    assert (await client.get(path)).status_code == 404
    rt.browsing.discovery.remember_account("100")
    old = rt.daily_memory.history_turn_available
    monkeypatch.setattr(rt.daily_memory, "history_turn_available",
                        lambda scope, key, owner: key != "turn:" + b["request_id"] and old(scope, key, owner))
    assert (await client.get(path)).status_code == 409
    blocked = (await client.get(f"{CHAT}/turns/{c['request_id']}")).json()
    assert blocked["reply_anchor"]["unavailable"] and not blocked.get("topic")
    assert "第二镜头 replied" not in str(blocked)
    assert (await client.get(f"{CHAT}/turns/{sibling['request_id']}/topic")).is_success
    await client.delete(CHAT)
    assert (await client.get(path)).status_code == 404


async def test_topic_route_only_uses_unique_authorized_dialogue_quote(studio, monkeypatch):
    from tuber_studio.agent.chat.router.intent_mapper import _route_from_tool_call, route_to_chat_intent

    rt, client = studio
    wires = {}
    routes = {}
    quotes = {"接着说": "剪辑根话题", "新话题": "", "不明确": "根话题"}
    async def route(ctx, char, account, request_id, data, task_context, **kwargs):
        routes[data.message] = kwargs["history"]
        args = {"history_quote": quotes.get(data.message, "")}
        return await route_to_chat_intent(ctx, _route_from_tool_call("chat", args), data, char, task_context)

    async def generate(messages, **kwargs):
        wires[messages[-1]["content"]] = messages
        return "受控答复"

    monkeypatch.setattr(turn_router, "route_chat_turn", route)
    monkeypatch.setattr(rt.chat_llm, "generate_text_stream", generate, raising=False)
    first = await turn(client, "剪辑根话题")
    await turn(client, "分支私有句", reply_to_message_id=first["assistant_message_id"])
    await turn(client, "演出根话题")
    result = await turn(client, "接着说")
    assert "reply_anchor" not in result and result["topic"]["id"] == first["request_id"]
    assert "分支私有句" not in str(routes["接着说"])
    assert "剪辑根话题" in str(wires["接着说"]) and "演出根话题" not in str(wires["接着说"])
    for message in ("不明确", "新话题"):
        result = await turn(client, message)
        assert "topic" not in result
        assert "根话题" not in str(wires[message])


async def test_topic_reopens_from_sqlite_and_rechecks_ancestors_before_delivery(settings, monkeypatch):
    from contextlib import asynccontextmanager

    import httpx

    from tuber_studio.app import create_app

    @asynccontextmanager
    async def open_studio():
        app = create_app(settings)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
                headers={"Authorization": f"Bearer {settings.admin_token}"},
            ) as client,
        ):
            yield app.state.runtime, client

    entered, release = asyncio.Event(), asyncio.Event()

    async def route(ctx, char, account, request_id, data, *args, **kwargs):
        if data.message == "pending":
            entered.set()
            await release.wait()
        result = ChatIntent(action="chat")
        result._identity_reply = True
        result._reply_markdown = data.message + " answered"
        return result

    monkeypatch.setattr(turn_router, "route_chat_turn", route)
    async with open_studio() as (_, first):
        root = await turn(first, "a")
        child = await turn(first, "b", reply_to_message_id=root["assistant_message_id"])
        path = f"{CHAT}/turns/{child['request_id']}/topic"
        before = (await first.get(path)).raise_for_status().json()

    async with open_studio() as (rt, second):
        assert (await second.get(path)).raise_for_status().json() == before
        leaf = await turn(second, "c", reply_to_message_id=child["assistant_message_id"])
        assert leaf["topic"]["id"] == root["request_id"]
        identity = str(uuid4())
        request = asyncio.create_task(second.post(CHAT, json={
            "request_id": identity, "message": "pending", "reply_to_message_id": leaf["assistant_message_id"],
        }))
        try:
            await asyncio.wait_for(entered.wait(), 2)
            allowed = rt.daily_memory.history_turn_available
            monkeypatch.setattr(rt.daily_memory, "history_turn_available", lambda scope, key, owner: (
                key != "turn:" + root["request_id"] and allowed(scope, key, owner)
            ))
        finally:
            release.set()
        assert (await request).status_code == 409
        assert (await second.get(path)).status_code == 409
        assert "pending answered" not in (await second.get(CHAT)).text
        row = rt.store.one("SELECT result FROM operator_chat_turns WHERE request_id=?", (identity,))
        assert not row or "pending answered" not in row["result"]
