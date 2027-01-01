"""Authenticated workbench create/read exercises the real turn, renderer, SQLite and PNG response."""

import json
from io import BytesIO
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from tests.support.pictures import LocalComposition
from tuber_studio.agent.chat import router
from tuber_studio.agent.chat.pictures import WorkbenchPictures
from tuber_studio.app import create_app
from tuber_studio.core.skill_plugins import matching_commands
from tuber_studio.infra.inference.responses_provider import FunctionCall, ResponseTurn

CHAT = "/api/v1/agent/chat"


def test_workbench_draw_produces_authenticated_png_and_clear_erases_it(settings):
    app = create_app(settings)
    rt = app.state.runtime
    rt.operation_llm = composer = LocalComposition()
    client = TestClient(app)
    client.post("/api/v1/system/auth/login", json={"token": settings.admin_token}).raise_for_status()
    rid = str(uuid4())
    path = f"{CHAT}/turns/{rid}/picture"
    message = {"request_id":rid, "message":"/画 在有月光的水边，画我们两个一起喝热茶。"}
    first = client.post(CHAT, json=message).raise_for_status().json()
    assert first["card"] == {"type":"original_picture","data":{"width":640,"height":512,"source_kind":"drawing","plan_origin":"procedural"}}
    assert "picture_receipt" not in first
    raw = client.get(path).raise_for_status()
    assert raw.headers["content-type"] == "image/png" and "no-store" in raw.headers["cache-control"]
    with Image.open(BytesIO(raw.content)) as im:
        im.load()
        assert im.format == "PNG" and im.size == (640,512)
        assert len(im.convert("RGB").getcolors(maxcolors=640*512))>100
    assert TestClient(app).get(path).status_code in {401,403}
    assert client.post(CHAT, json=message).json()["card"] == first["card"]
    assert not composer.requests
    assert client.get(CHAT).json()["turns"][-1]["card"] == first["card"]
    assert client.get(f"{CHAT}/turns/{uuid4()}/picture").status_code == 404
    rt.plugins.get_registry("skill").set_enabled("create_image", False)
    assert client.get(path).status_code == 404
    rt.plugins.get_registry("skill").set_enabled("create_image", True)
    assert client.get(path).status_code == 404  # no resurrection after a grant change
    assert client.delete(CHAT).raise_for_status().json()["ok"]
    assert client.get(path).status_code == 404
    assert not rt.store.one("SELECT artifact_id FROM operation_image_artifacts WHERE 1")


def test_routed_natural_request_uses_same_artifact_not_a_gallery_item(settings, monkeypatch):
    app = create_app(settings)
    rt = app.state.runtime
    rt.operation_llm = composer = LocalComposition()
    client = TestClient(app)
    client.post("/api/v1/system/auth/login", json={"token": settings.admin_token}).raise_for_status()
    rid = str(uuid4())
    text = "你可以画一幅印象里我们两个的合照吗？"
    direct = next(t for t in router.route_tools(rt) if t["name"] == "direct_action")
    assert "create_image" in direct["parameters"]["properties"]["action"]["enum"]
    async def choose_drawing(**kwargs):
        assert json.loads(kwargs["input"][-1]["content"])["message"] == text
        direct_tool=next(tool for tool in kwargs["tools"] if tool["name"]=="direct_action")
        assert "draw_canvas" in direct_tool["parameters"]["properties"]["creative_call"]["properties"]["tool"]["enum"]
        return ResponseTurn("route-picture", (FunctionCall("call-picture", "direct_action", {"action":"create_image",
            "creative_call":{"tool":"draw_canvas","composition":{"subject":"pair","setting":"night"}}}),), "", {})
    monkeypatch.setattr(rt.llm, "uses_model_card", True, raising=False)
    monkeypatch.setattr(rt.llm, "capacity_window", 8192, raising=False)
    monkeypatch.setattr(rt.tasks, "responses_client", lambda: choose_drawing)
    first = client.post(CHAT,json={"request_id":rid,"message":text})
    assert first.status_code == 200, first.text
    assert first.json()["card"]["type"] == "original_picture"
    assert client.get(f"{CHAT}/turns/{rid}/picture").content.startswith(b"\x89PNG\r\n\x1a\n")
    assert composer.requests == []
    rt.plugins.get_registry("skill").set_enabled("create_image", False)
    direct = next(t for t in router.route_tools(rt) if t["name"] == "direct_action")
    assert "create_image" not in direct["parameters"]["properties"]["action"]["enum"]


@pytest.mark.asyncio
async def test_other_channels_and_image_discussion_do_not_match_the_maker(settings):
    rt = create_app(settings).state.runtime
    reg = rt.plugins.get_registry("skill")
    assert not await matching_commands(reg, "/画 a moon", direct_chat=False)
    assert not WorkbenchPictures.match_owner_command("不要画，我只想讨论构图。")
    assert not WorkbenchPictures.match_owner_command("发个现成的表情包")
