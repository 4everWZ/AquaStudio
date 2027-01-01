"""A private, source-bound draft remains addressable while its owner keeps chatting."""

import asyncio
from uuid import uuid4

from tests.support.agent_helpers import CHAT, SOURCE, turn, wait_status
from tests.support.agent_helpers import studio as studio
from tests.support.chat_handoff import DRAFT_REQUEST, ORIGINAL_REQUEST, REFERENCE, install_draft_editor


async def test_owner_keeps_chatting_with_private_reply_draft_in_progress(studio, monkeypatch):
    rt, client = studio
    task_id = str(uuid4())
    working, release, front_calls = install_draft_editor(rt, monkeypatch)
    try:
        original = await turn(client, ORIGINAL_REQUEST)
        assert "#reply12" in str(original["sources"])
        before = len(front_calls)
        accepted = await turn(client, DRAFT_REQUEST, request_id=task_id, stream=True)
        assert accepted["card"]["data"]["id"] == task_id and "先不发" in accepted["reply_text"]
        assert len(front_calls) == before
        await asyncio.wait_for(working.wait(), 8)
        # Same request replay and a fresh history read do not enqueue another job.
        assert (await turn(client, DRAFT_REQUEST, request_id=task_id))["card"]["data"]["id"] == task_id
        assert sum(job["id"] == task_id for job in rt.tasks.activity()) == 1
        pending = (await client.get(CHAT)).raise_for_status().json()
        assert [t["request_id"] for t in pending["turns"]].count(task_id) == 1
        assert not (await client.post(f"{CHAT}/turns/{task_id}/stop-generation")).json()["stopping"]
        normal = await asyncio.wait_for(turn(client, "先聊点别的吧", stream=True), 4)
        assert normal["reply_text"] == "今天聊海边吧。" and not normal.get("card")
        assert rt.tasks.current(task_id)["status"] == "running"
    finally:
        release.set()
    await wait_status(rt.tasks, task_id, "completed")
    history = (await client.get(CHAT)).raise_for_status().json()
    delivered, = [t for t in history["turns"] if t.get("task_delivery")]
    assert delivered["task_delivery"]["task_id"] == task_id
    assert "回复草稿（未发送）" in delivered["reply_text"] and "#reply12" in delivered["reply_text"]
    assert (await client.get(f"{CHAT}/turns/{delivered['request_id']}")).json() == delivered
    assert rt.tasks.workspace.latest(task_id)["body"] == delivered["reply_text"]
    assert "已核对的参考资料" in delivered["reply_text"] and REFERENCE in delivered["reply_text"]
    assert {step["tool"] for step in rt.tasks.current(task_id)["steps"]} == {"workshop_lookup", "web_search", "web_page"}

async def test_changed_original_cannot_become_a_background_draft(studio, monkeypatch):
    rt, client = studio
    install_draft_editor(rt, monkeypatch)
    original = await turn(client, ORIGINAL_REQUEST)
    assert "#reply12" in str(original["sources"])
    rt.store.execute("UPDATE browsing_comment_timeline SET text=? WHERE resource=? AND comment_id=?",
                     ("原评已被编辑", SOURCE, "12"))
    request_id = str(uuid4())
    answer = await turn(client, DRAFT_REQUEST, request_id=request_id)
    assert "重新选定" in answer["reply_text"] and not answer.get("card")
    assert rt.tasks.current(request_id) is None
