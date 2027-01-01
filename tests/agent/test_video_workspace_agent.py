"""Real API/task/artifact and capability-event boundaries; model calls are controlled choices."""

from __future__ import annotations

import io
import json
import time
import zipfile
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from tests.support.operations_helpers import ControlledPlatform
from tuber_studio.agent.heartbeat.observation_hook import collect_and_record_observations
from tuber_studio.agent.skills.remotion_video import execute_remotion_tool
from tuber_studio.agent.tasks import delegation
from tuber_studio.app import create_app
from tuber_studio.core.observations import ObservationContext
from tuber_studio.infra.inference.responses_provider import FunctionCall, ResponseTurn
from tuber_studio.operations.channels.dynamics.life_sources import (
    life_seed,
    publication_surface,
    topic_catalog,
)
from tuber_studio.operations.channels.dynamics.observation_sources import (
    promote_observation_to_dynamic_draft,
    public_observation_sources,
)
from tuber_studio.persona.memory.observations import ObservationLedger

CHAT = "/api/v1/agent/chat"
MILESTONE = "milestone_editable_motion_video"


def video_plan():
    return {
        "title": "Editable motion qualification",
        "summary": "Original synthetic scene",
        "tags": ["test"],
        "sources": [{"source_id": "topic", "kind": "operator_topic"}],
        "include_avatar": False,
        "bgm_enabled": False,
        "width": 1280,
        "height": 720,
        "scenes": [
            {
                "scene_id": "first",
                "heading": "Original scene",
                "template": "MotionScene",
                "lines": [],
                "avatar_layout": "hidden",
                "transition": "cut",
                "visual_props": {
                    "motion": {
                        "duration_seconds": 1.0,
                        "layers": [
                            {
                                "id": "title",
                                "kind": "text",
                                "text": "Initial graph",
                                "x": 0.1,
                                "y": 0.18,
                                "width": 0.8,
                                "height": 0.25,
                            }
                        ],
                    }
                },
            }
        ],
    }


def setup_app(settings, tmp_path):
    app = create_app(settings, adapter=ControlledPlatform())
    runtime = app.state.runtime
    skill = runtime.remotion_skill
    skill.studio_dir = Path(__file__).resolve().parents[2] / "remotion-studio"
    skill.renders_root = tmp_path / "renders"
    return app, runtime, skill


async def test_chat_native_video_workspace_and_actual_editable_archive(settings, tmp_path, monkeypatch):
    app, rt, skill = setup_app(settings, tmp_path)
    await rt.heartbeat.close()

    async def router(**kwargs):
        message = json.loads(kwargs["input"][-1]["content"])["message"]
        assert "video_production" in kwargs["input"][0]["content"]
        if "知道" in message:
            method, args = "instant_read", {"action": "workbench_capabilities"}
        else:
            method, args = (
                "delegate_task",
                {"goal": message, "deliverable": "可编辑 ZIP，不投稿", "profile": "video_production"},
            )
        return ResponseTurn("response", (FunctionCall("route", method, args),), "", {})

    async def front_stream(*args, **kwargs):
        return "已交办。"

    monkeypatch.setattr(rt.llm, "uses_model_card", True, raising=False)
    monkeypatch.setattr(rt.llm, "capacity_window", 8192, raising=False)
    monkeypatch.setattr(rt.llm, "generate_text_stream", front_stream, raising=False)
    monkeypatch.setattr(rt.tasks, "responses_client", lambda: router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://127.0.0.1") as client:
        receipt = (
            (
                await client.post(
                    CHAT, json={"request_id": str(uuid4()), "message": "你知道新 Code2Video 能做什么吗？"}
                )
            )
            .raise_for_status()
            .json()
        )
        assert "多层动效" in receipt["reply_text"] and "编辑" in receipt["reply_text"]
        task = (
            (
                await client.post(
                    CHAT,
                    json={
                        "request_id": str(uuid4()),
                        "message": "帮我做个一秒多层动效，给可编辑工程，不发布。",
                    },
                )
            )
            .raise_for_status()
            .json()
        )
        task_id = task["card"]["data"]["id"]
        assert rt.tasks.current(task_id)["plan"]["delegation_brief"]["profile"] == "video_production"

        async def step(name, args):
            async def worker(**kwargs):
                assert name in {t["name"] for t in kwargs["tools"]}
                return ResponseTurn(str(uuid4()), (FunctionCall(str(uuid4()), name, args),), "", {})

            monkeypatch.setattr(rt.tasks, "responses_client", lambda: worker)
            await delegation.advance(rt.tasks, rt.tasks.current(task_id))
            await rt.tasks._step(rt.tasks.current(task_id))
            result = rt.tasks.current(task_id)["steps"][-1]["result"]
            assert result["ok"], result
            return result

        capabilities = await step(
            "video_workspace", {"action": "capabilities", "reference_query": "deck deal flyin"}
        )
        assert capabilities["motion_graph"] and capabilities["editable_export"]
        assert capabilities["publication"] == "preview_review_only"
        assert capabilities["native_editor_open_verified"] is False
        generated = await step("generate_remotion_project", {"plan": video_plan()})
        jid = generated["job_id"]
        current = await step("video_workspace", {"action": "inspect", "job_id": jid, "scene_id": "first"})
        patch = deepcopy(current["scene"]["visual_props"])
        patch["motion"]["layers"][0]["text"] = "Actually edited"
        edited = await step(
            "video_workspace",
            {
                "action": "edit",
                "job_id": jid,
                "scene_id": "first",
                "expected_revision": current["revision"],
                "patch": {"visual_props": patch},
            },
        )
        assert edited["structural_changed"] and edited["affected_scenes"] == ["first"]
        invalid = await execute_remotion_tool(
            skill,
            "video_workspace",
            {"action": "export", "job_id": jid, "expected_revision": current["revision"]},
        )
        assert invalid["ok"] is False
        await step("generate_remotion_project", {"job_id": jid})
        current = await step("video_workspace", {"action": "inspect", "job_id": jid})
        exported = await step(
            "video_workspace", {"action": "export", "job_id": jid, "expected_revision": current["revision"]}
        )
        response = (await client.get(exported["media"]["editable"])).raise_for_status()
        assert len(response.content) == exported["size_bytes"]
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            assert {
                "src/templates/MotionScene.tsx",
                "timeline.json",
                "props.json",
                "public/narration.wav",
            } <= set(archive.namelist())
            assert b"Actually edited" in archive.read("timeline.json")
        assert "project_dir" not in current
        assert skill.get_job(jid)["status"] != "published"
        original = skill.get_job(jid)["account_id"]
        rt.store.execute("UPDATE remotion_video_jobs SET account_id=? WHERE id=?", ("unrelated-account", jid))
        blocked = await execute_remotion_tool(skill, "video_workspace", {"action": "inspect", "job_id": jid})
        assert blocked["ok"] is False
        rt.store.execute("UPDATE remotion_video_jobs SET account_id=? WHERE id=?", (original, jid))


async def test_actual_capability_transition_is_an_optional_life_topic(settings, tmp_path):
    _, rt, skill = setup_app(settings, tmp_path)
    await rt.heartbeat.close()
    initial = skill.workspace_capabilities()
    if not initial["render_ready"]:
        pytest.skip(
            "Existing physical Remotion dependencies/browser/FFmpeg are required for actual readiness test"
        )
    assert initial["motion_graph"]
    hub = rt.plugins
    plugin = hub.get_registry("observation").get("system_evolution")
    ledger = ObservationLedger(rt.store)
    rt.browsing.discovery.remember_account("100")
    dynamics = rt.browsing.dynamics
    assert dynamics._source_account() == "100"
    ctx = ObservationContext(character_id=rt.character["id"], account_id="100", now_ts=time.time())

    async def collect():
        return await collect_and_record_observations(
            rt,
            ledger,
            account_id=ctx.account_id,
            character_id=ctx.character_id,
            now=ctx.now_ts,
            skip_plugin_ids={
                p.meta.id
                for p in hub.get_registry("observation").enabled_plugins()
                if p.meta.id != "system_evolution"
            },
        )

    hub.set_enabled("video_template", "motion_scene", False)
    assert (await collect())["recorded"] == []
    hub.set_enabled("video_template", "motion_scene", True)
    batch = await collect()
    assert not batch["errors"]
    rows = ledger.query_public(
        character_id=ctx.character_id, account_id=ctx.account_id, include_fictional=False
    )
    (row,) = [r for r in rows if r["evidence"].get("qualified_milestone") == MILESTONE]
    assert row["evidence"]["public_upgrade"] and row["surface_policy"] == "proactive_eligible"
    assert "已制作" not in row["plain_fact"]
    assert MILESTONE not in row["plain_fact"] and "http" not in row["plain_fact"]
    assert any(e.source_id == row["id"] for e in plugin.owner_experiences(ctx))
    owner = rt.world_state.owner_context(rt.character, ctx.account_id)
    assert row["plain_fact"] in owner.context
    assert row["id"] in owner.audit["owner_experiences"]["sources"]
    source_id = "obs:" + row["id"]

    def sources(account=ctx.account_id, character=ctx.character_id):
        return [
            s
            for s in public_observation_sources(
                rt.store, character_id=character, account_id=account, bound_ids=[source_id], plugins=hub
            )
            if s["id"] == source_id
        ]

    assert not sources("unrelated") and not sources("") and not sources(character="unrelated")
    (source,) = sources()
    assert life_seed(source) and topic_catalog([source]) == [source]
    assert source == next(s for s in dynamics._sources(purpose="dynamic") if s["id"] == source_id)
    wait = {"action": "wait", "reason": "先自己看看新能力"}
    assert publication_surface(wait, [source], [source]) == wait
    assert source_id in {s["id"] for s in dynamics._candidate_pool([], False, life_only=True)}
    actual_reflection = {"action": "post", "source_ids": [source_id], "content": "终于能试试自己编排分镜了。"}
    assert publication_surface(actual_reflection, [source], [source])["life_publication_basis"] == "own_life"
    assert rt.store.one("SELECT COUNT(*) n FROM dynamic_posts")["n"] == 0
    # Explicit owner request is only a pending draft, not a spontaneous publication.
    draft = promote_observation_to_dynamic_draft(dynamics, rt.store, observation_id=row["id"])
    assert draft["status"] == "pending_review"
    assert dynamics._valid_sources(dynamics._post(draft["post_id"]))
    hub.set_enabled("video_template", "motion_scene", False)
    assert not dynamics._valid_sources(dynamics._post(draft["post_id"]))
    with pytest.raises(PermissionError, match="实时能力"):
        promote_observation_to_dynamic_draft(dynamics, rt.store, observation_id=row["id"])
    assert not sources() and not any(e.source_id == row["id"] for e in plugin.owner_experiences(ctx))
    assert row["plain_fact"] not in rt.world_state.owner_context(rt.character, ctx.account_id).context
    assert not any(s["id"] == source_id for s in dynamics._sources(purpose="dynamic"))
    ledger.record_many(await plugin.collect(ctx))
    hub.set_enabled("video_template", "motion_scene", True)
    inserted = ledger.record_many(await plugin.collect(ctx))
    assert not any(
        r["inserted"] and r["item"]["evidence"].get("qualified_milestone") == MILESTONE for r in inserted
    )
