"""Deterministic model and editor; all task state, tools and persistence are real."""

import asyncio
import json

from tests.support.agent_helpers import SOURCE, seed_workshop
from tuber_studio.agent.tasks.delivery import PrivateDelivery
from tuber_studio.agent.tasks.tools import factory as task_tools
from tuber_studio.infra.inference.responses_provider import FunctionCall, ResponseTurn

REFERENCE = "https://example.org/research/whales"
DRAFT_REQUEST = "帮我查这条原评用的资料，拟一条回复，先别发"
ORIGINAL_REQUEST = "找一下已读的那条鲸鱼叫声的原评论"


def install_draft_editor(rt, monkeypatch):
    seed_workshop(rt)
    targets = [FunctionCall("c1", "instant_read", {
        "action": "workshop_lookup", "collection": "comment", "terms": ["鲸鱼叫声"],
    }), FunctionCall("c2", "delegate_task", {
        "goal": "核对原评并拟回复", "deliverable": "带出处的私有回复草稿",
        "constraints": ["先别发"], "profile": "comment_reply_draft", "material_refs": ["obj1"],
    }), FunctionCall("c3", "chat", {})]
    async def search(query, **kwargs):
        assert query == "鲸类录音参考"
        return [REFERENCE]

    async def fetch_page(value):
        assert str(value) == REFERENCE
        return {"url": REFERENCE, "title": "水听器录音资料", "excerpt": "通过水听器记录鲸类声音。"}

    monkeypatch.setattr(task_tools, "search_public_web", search)
    monkeypatch.setattr(task_tools, "fetch_excerpt", fetch_page)
    reads = iter([FunctionCall("w1", "web_search", {"query": "鲸类录音参考"}),
                  FunctionCall("w2", "web_page", {"web_fetch": REFERENCE})])
    working = asyncio.Event()
    release = asyncio.Event()
    front_calls = []

    async def provider(input, tools, **kwargs):
        names = {tool["name"] for tool in tools}
        if "submit_materials" not in names:
            return ResponseTurn("router", (targets.pop(0),), "", {})
        # The real tool catalog and committed workshop receipt, not model-generated sources.
        assert names <= {"workshop_lookup", "web_search", "web_page", "submit_materials", "ask_owner"}
        task = next(rt.tasks.current(job["id"]) for job in rt.tasks.activity() if job["status"] == "running")
        original = task["steps"][0]["result"]["items"][0]
        assert original["identity"] == f"comment:{SOURCE}:12:12"
        assert original["href"].endswith("#reply12") and "鲸鱼叫声" in original["entries"][0]["text"]
        if read := next(reads, None):
            return ResponseTurn("worker", (read,), "", {})
        evidence = json.loads(input[1]["content"])["saved_evidence"]
        for frame in input[2:]:
            if frame.get("type") == "function_call_output":
                evidence.update(json.loads(frame["output"])["evidence"])
        key = next(key for key, item in evidence.items() if "鲸鱼叫声" in str(item))
        web = next(key for key, item in evidence.items() if "通过水听器记录鲸类声音" in str(item))
        product = {"items": [{"title": "原楼回复草稿", "rationale": "你录到的鲸鱼叫声很有意思，谢谢分享！",
                              "sources": [key, web]}], "gaps": []}
        return ResponseTurn("worker", (FunctionCall("c4", "submit_materials", product),), "", {})

    async def editor(task, evidence):
        working.set()
        await release.wait()
        return PrivateDelivery.model_validate(task["plan"]["candidate"])

    async def chat(messages, **kw):
        front_calls.append(messages[-1]["content"])
        return "今天聊海边吧。"

    monkeypatch.setattr(rt.tasks, "responses_client", lambda: provider)
    monkeypatch.setattr(rt.tasks, "edit_delivery", editor)
    monkeypatch.setattr(rt.chat_llm, "uses_model_card", True, raising=False)
    monkeypatch.setattr(rt.chat_llm, "capacity_window", 8192, raising=False)
    monkeypatch.setattr(rt.chat_llm, "generate_text_stream", chat, raising=False)
    return working, release, front_calls
