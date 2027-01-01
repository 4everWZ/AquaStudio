import asyncio
from datetime import UTC, datetime

import httpx
from fastapi.testclient import TestClient

from tests.support.operations_helpers import ControlledPlatform
from tests.support.video_production import ready
from tuber_studio.agent.skills.remotion_packaging import build_brief
from tuber_studio.agent.skills.remotion_video import execute_remotion_tool
from tuber_studio.app import create_app
from tuber_studio.plugins.bilibili.backend.dynamics.public_activity_catalog import (
    CATALOG_API,
    read_public_activity_catalog,
)


def example(*_args):
    return {
        "title": "纸张动画怎么做", "summary": "用 Remotion 做一个折纸动画。",
        "tags": ["Remotion", "世界杯", "模型"],
        "sources": [{"source_id": "topic", "kind": "operator_topic"}],
        "include_avatar": False,
        "scenes": [
            {"scene_id": "paper", "template": "TitleCard", "heading": "纸张的厚度",
             "lines": [{"text": "一张纸对折十次有多厚？"}]},
            {"scene_id": "frames", "template": "QuoteSpotlight", "heading": "让数字跟上配音",
             "lines": [{"text": "用 Remotion 把动画与合成配音对齐。", "emphasis": ["Remotion"]}]},
        ],
    }


def test_offline_angles_and_tag_evidence():
    p = example()
    r = build_brief(p, audience="creators", version="cut")
    assert len(r.options) == 3
    assert len({v.title for v in r.options}) == 3
    assert all(len(v.title) <= 80 and len(v.summary) <= 250 and v.evidence for v in r.options)
    assert "一张纸对折十次有多厚？" in r.options[1].title
    assert [(t.label, t.evidence) for t in r.tags if t.label == "Remotion"] == [("Remotion", "frames")]
    assert {"世界杯", "模型"}.issubset(r.excluded)
    assert "语音合成" in {t.label for t in r.tags}
    assert r.activities.status == "not_requested"


def test_labels_shown_on_screen_are_evidence_and_product_names_are_not_split():
    p = example()
    s = p["scenes"][0]
    s["heading"] = "Tuber Studio 作品"
    s["visual_props"] = {"diagram_nodes": [{"label": "Kokoro", "sublabel": "语音合成"}],
                         "uploaded_image_file": "uploads/SecretPromo.png",
                         "extra_props": {"operator_note": "UnreleasedTag"}}
    p["tags"] = ["Tuber Studio", "Kokoro", "SecretPromo", "UnreleasedTag"]
    b = build_brief(p, audience="developers", version="cut")
    assert {"Tuber Studio", "Kokoro", "语音合成"} <= {v.label for v in b.tags}
    assert {"Studio", "Tuber", "SecretPromo", "UnreleasedTag"}.isdisjoint(v.label for v in b.tags)
    assert b.excluded == ["SecretPromo", "UnreleasedTag"]


def test_long_episode_pitch_reaches_beyond_the_intro_and_audience_changes_evidence():
    p = example()
    scenes = []
    for i in range(3):
        for kind, heading, line in [
            ("story","从生活里的例子讲起","第一次看这段，可以试试看。"),
            ("dev","代码与回执","队列状态、网关时钟和接口代码怎么接？"),
            ("media","剪辑与配音","字幕、原声和分镜，怎样避免剪错切口？"),
        ]:
            scenes.append(dict(scene_id=f"{kind}{i}", heading=f"{heading}{i}", lines=[{"text":line}]))
    p["scenes"] = scenes
    developers = build_brief(p, audience="developers", version="cut")
    creators = build_brief(p, audience="creators", version="cut")
    assert developers.options[0].evidence == [f"dev{i}" for i in range(3)]
    assert creators.options[0].evidence == [f"media{i}" for i in range(3)]


async def test_public_catalog_dates_relevance_and_isolation():
    t = datetime(2026, 12, 23, tzinfo=UTC)
    base = {"name": "公开 Remotion 动画挑战", "stime": int(t.timestamp()) - 60, "etime": int(t.timestamp()) + 3600,
            "pc_url": "https://www.bilibili.com/blackboard/era/example.html"}
    rows = [base, base | {"name": "无关汽车AI", "desc": "学AI"}, base | {"etime": 1},
            base | {"stime": int(t.timestamp()) + 30}, base | {"pc_url": "https://example.com/untrusted"},
            base | {"pc_url": "https://www.bilibili.com@localhost/blackboard/era/x"},
            base | {"pc_url": "https://www.bilibili.com:8443/blackboard/era/x"},
            base | {"pc_url": "javascript:alert(1)"}, base]
    calls = []
    def mock(req):
        calls.append(req)
        return httpx.Response(200, json={"code": 0, "data": {"list": rows}})
    async with httpx.AsyncClient(transport=httpx.MockTransport(mock)) as http:
        result = await read_public_activity_catalog(["Remotion", "AI"], client=http, now=t)
    assert len(calls) == 1 and calls[0].method == "GET" and str(calls[0].url).startswith(CATALOG_API + "?")
    assert "Remotion" not in str(calls[0].url) and not calls[0].headers.get("Cookie")
    assert [(a["name"], a["status"]) for a in result["leads"]] == [(base["name"], "rules_required")]
    assert result["examined"] == len(rows)
    attempts = []
    def denied(req):
        attempts.append(req)
        return httpx.Response(412)
    async with httpx.AsyncClient(transport=httpx.MockTransport(denied)) as http:
        offline = await read_public_activity_catalog(["Remotion"], client=http, now=t)
    assert offline["status"] == "unavailable" and not offline["leads"] and len(attempts) == 1


def test_source_links_and_protocol_tags():
    p = example()
    p["summary"] = "开发资料：" + "折叠纸张与时间对齐。" * 16 + " https://github.com/example/very-specific-source"
    p["tags"].append("C#")
    p["scenes"][0]["lines"][0]["text"] += "用 C# 对照这个样片。"
    r = build_brief(p, audience="developers", version="cut")
    if len(p["summary"]) <= 250:
        assert r.options[0].summary == p["summary"]
    for option in r.options:
        assert len(option.summary) <= 250 and "https://github.com/example/very-specific-source" in option.summary
        assert option.summary.count("https://") == 1
    assert "C#" in {t.label for t in r.tags}


def test_reviewed_campaign_rules_use_measured_cut_and_expire():
    from tuber_studio.plugins.bilibili.backend.dynamics.public_activity_catalog import assess_rules
    instant = datetime(2026, 12, 23, tzinfo=UTC)
    both = ["AI Agent", "开源项目"]
    stats = {"passed": True, "probed_duration_seconds": 61, "width": 1920, "height": 1080}
    rule = assess_rules(both, stats, instant)[0]
    assert rule["decision"] == "manual_review"
    assert [x["outcome"] for x in rule["checks"][:3]] == ["pass", "pass", "check"]
    assert rule["topic"] == "B站AI创造公开赛" and rule["url"].startswith("https://www.bilibili.com/opus/")
    assert assess_rules(both, stats | {"probed_duration_seconds": 59}, instant)[0]["decision"] == "incompatible"
    assert assess_rules(both, stats | {"height": 1920, "width": 1080}, instant)[0]["decision"] == "incompatible"
    dry = assess_rules(both, stats | {"dry_run": True}, instant)[0]
    assert all(x["outcome"] == "check" for x in dry["checks"])
    assert not assess_rules(["游戏"], stats, instant)
    assert not assess_rules(both, stats, datetime(2027, 2, 1, tzinfo=UTC))
    assert not assess_rules(both, stats, datetime(2027, 1, 6, 16, 1, tzinfo=UTC))


def test_brief_http_chat_edit_round_trip(settings, tmp_path):
    app = create_app(settings, adapter=ControlledPlatform())
    with TestClient(app, headers={"Authorization": "Bearer " + settings.admin_token}) as client:
        rt = app.state.runtime
        skill = rt.remotion_skill
        skill.renders_root = tmp_path / "renders"
        skill.planner_fn = example
        prefix = "/api/v1/operations/videos"
        ident = client.post(prefix + "/plan", json={"topic": "折纸动画"}).raise_for_status().json()["job_id"]
        url = prefix + "/" + ident
        ready(rt, ident)
        original_revision = client.get(url).json()["job"]["revision"]
        previous = skill.get_job(ident)
        initial = client.post(url + "/publication-brief", json={}).raise_for_status().json()
        assert initial["activities"]["status"] == "not_requested"
        assert skill.get_job(ident)["plan"] == previous["plan"]
        chat = asyncio.run(execute_remotion_tool(skill, "prepare_video_metadata", {"job_id": ident}))
        assert chat == initial and chat["tags"] and initial["options"]
        option = initial["options"][1]
        request = {"job_id": ident, "expected_version": initial["version"], "title": option["title"],
                   "summary": option["summary"], "tags": [x["label"] for x in initial["tags"]]}
        result = client.put(url + "/publication-metadata", json=request).raise_for_status().json()
        assert result["saved"] and result["version"] != initial["version"]
        assert skill.get_job(ident)["content_hash"] == previous["content_hash"]
        assert client.get(url).json()["job"]["plan"]["title"] == option["title"]
        assert client.put(url + "/publication-metadata", json=request).status_code == 409
        assert client.put(url + "/publication-metadata", json=request | {"job_id": "wrong"}).status_code == 409
        assert client.put(url + "/publication-metadata", json=request | {"summary": "字" * 251}).status_code == 422
        revised = request | {"expected_version": result["version"], "title": "自选标题"}
        changed = asyncio.run(execute_remotion_tool(skill, "save_video_metadata", revised))
        assert changed["saved"] and client.get(url).json()["job"]["plan"]["title"] == "自选标题"
        assert not skill.get_job(ident)["receipt"]
        assert client.patch(url + "/plan", json={"title": "旧稿", "expected_revision": original_revision}).status_code == 409
        assert skill.get_job(ident)["title"] == "自选标题"
        revision = client.get(url).json()["job"]["revision"]
        for tags in (["a,b"], ["x", "X"], ["#活动"]):
            assert client.patch(url + "/plan", json={"tags": tags, "expected_revision": revision}).status_code == 400
        long = client.patch(url + "/plan", json={"expected_revision": revision, "summary": "字" * 251}).raise_for_status().json()
        assert not long["job"]["publication_gate"]["can_publish"] and "250" in long["job"]["publication_gate"]["reason"]


async def test_activity_candidates_isolate_missing_method_and_invalid_result(settings, store):
    from types import SimpleNamespace

    from tuber_studio.core.plugins import PluginMeta, PluginRegistry
    from tuber_studio.operations.campaigns import CampaignService

    channels = PluginRegistry("channel")
    service = CampaignService(SimpleNamespace(store=store), channels, None)
    calls = []

    def candidate(key, status=None):
        entry = SimpleNamespace(meta=PluginMeta(domain="channel", id=key, name=key, capabilities=["public_video_activity_catalog"]))
        if status:
            async def read(labels, *, cut):
                calls.append(key)
                return {"status": status}
            entry.public_video_activity_catalog = read
        channels.register(entry)

    candidate("missing")
    candidate("invalid", "not_valid")
    candidate("working", "no_match")
    assert (await service.public_video_activity_catalog(["test"], cut={}))["status"] == "no_match"
    assert calls == ["invalid", "working"]
    assert {h.plugin_id for h in channels.list_health() if h.status == "degraded"} == {"missing", "invalid"}
    channels.set_enabled("working", False)
    assert (await service.public_video_activity_catalog([], cut={}))["status"] == "unavailable"
