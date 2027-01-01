"""Tests for L4 plugin wiring, system plugin governance routes, channel profiles, and Control Plane specs."""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from tuber_studio.agent.control import (
    ControlAuditStore,
    ControlPlaneEngine,
    ControlRegistry,
    SystemControlProvider,
)
from tuber_studio.app import create_app
from tuber_studio.core.channel_plugins import (
    BUILTIN_VISUAL_CHANNEL_PROFILES,
    ChannelPlugin,
    VisualChannelProfile,
)
from tuber_studio.core.control_plane import ControlBatch, ControlOp
from tuber_studio.core.live_plugins import PluginManifest
from tuber_studio.core.plugins import PluginHealth, PluginMeta
from tuber_studio.plugins.bilibili.backend.channel_plugin import (
    BilibiliChannelPlugin,
    BuiltinChannelPlugin,
)


@pytest.fixture
def client_with_runtime(settings, monkeypatch):
    monkeypatch.setenv("TUBER_ADMIN_TOKEN", settings.admin_token)
    app = create_app(settings)
    with TestClient(app, base_url="http://studio.example") as client:
        yield client, app.state.runtime


def _login(client: TestClient, token: str) -> None:
    client.post("/api/v1/system/auth/login", json={"token": token}).raise_for_status()


class _SchemaConfigPlugin:
    def __init__(self, plugin_id: str = "test_obs", *, t2: bool = False) -> None:
        caps = ["risk_tier:T2"] if t2 else []
        self.meta = PluginMeta(
            id=plugin_id,
            domain="observation",
            name="测试观察源",
            description="用于验证 config_schema 与启停。",
            capabilities=caps,
            config_schema={
                "type": "object",
                "properties": {
                    "interval_seconds": {"type": "integer", "minimum": 10, "maximum": 3600},
                    "mode": {"type": "string", "enum": ["fast", "deep"]},
                },
                "required": ["interval_seconds"],
                "additionalProperties": False,
            },
        )


class _BrokenChannelPlugin:
    def __init__(self) -> None:
        self.meta = PluginMeta(
            id="broken_channel",
            domain="channel",
            name="损坏渠道",
            description="用于验证单插件故障隔离。",
        )

    def visual_profile(self) -> VisualChannelProfile:
        raise RuntimeError("boom in visual_profile")

    def health(self) -> PluginHealth:
        return PluginHealth(plugin_id=self.meta.id, domain="channel", enabled=True, status="ready")


class _CustomWechatPlugin:
    def __init__(self, max_attachments: int = 9) -> None:
        self.max_attachments = max_attachments
        self.meta = PluginMeta(
            id="wechat_oa",
            domain="channel",
            name="微信公众号",
            description="外部插件化接入的渠道示例。",
        )

    def visual_profile(self) -> VisualChannelProfile:
        return VisualChannelProfile(
            channel_id="wechat_oa",
            platform="wechat",
            latency_budget="async_ok",
            delivery_style="bundled",
            max_attachments=self.max_attachments,
        )

    def health(self) -> PluginHealth:
        return PluginHealth(plugin_id=self.meta.id, domain="channel", enabled=True, status="ready")


class _MutexLivePlugin:
    def __init__(
        self,
        plugin_id: str,
        *,
        conflicts_with: list[str] | None = None,
        exclusive_slots: list[str] | None = None,
        active: bool = False,
    ) -> None:
        self._active = active
        self.manifest = PluginManifest(
            id=plugin_id,
            name=f"测试互斥插件 {plugin_id}",
            category="show",
            exclusive_slots=exclusive_slots or ["stage_activity"],  # type: ignore[arg-type]
            conflicts_with=conflicts_with or [],
            can_rotate=True,
            default_enabled=False,
        )

    def status(self, host: Any) -> dict[str, Any]:
        del host
        return {"active": self._active}

    def is_active(self, host: Any) -> bool:
        del host
        return self._active

    def has_blocking_task(self, host: Any) -> bool:
        del host
        return False

    async def on_activate(self, host: Any) -> dict[str, Any]:
        del host
        return {"ok": True}

    async def on_deactivate(self, host: Any, *, graceful: bool = True) -> dict[str, Any]:
        del host, graceful
        return {"ok": True}

    async def on_event(self, host: Any, event: Any, gift_resolution: Any = None) -> None:
        del host, event, gift_resolution
        return None

    async def on_tick(self, host: Any, *, now: float | None = None) -> None:
        del host, now
        return None

    async def execute_action(
        self,
        host: Any,
        action: str,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        del host, action, params
        return {"ok": True}

    def prompt_context(self, host: Any, event: Any = None) -> None:
        del host, event
        return None


def test_plugin_routes_require_admin_and_enforce_same_origin(client_with_runtime, settings):
    client, _ = client_with_runtime

    for method, url in (
        ("get", "/api/v1/system/plugins"),
        ("get", "/api/v1/system/channels/profiles"),
        ("patch", "/api/v1/system/plugins/channel/bilibili_dynamic"),
    ):
        resp = client.patch(url, json={"enabled": False}) if method == "patch" else client.get(url)
        assert resp.status_code == 401
        body = resp.json()
        assert set(body) == {"code", "message", "details"}
        assert body["code"] == "UNAUTHORIZED"

    _login(client, settings.admin_token)
    r403 = client.patch(
        "/api/v1/system/plugins/channel/bilibili_dynamic",
        headers={"Origin": "https://attacker.example"},
        json={"enabled": False},
    )
    assert r403.status_code == 403
    assert r403.json()["code"] == "CROSS_ORIGIN_FORBIDDEN"


def test_runtime_plugin_hub_wiring_and_channel_profiles(client_with_runtime, settings):
    client, runtime = client_with_runtime
    _login(client, settings.admin_token)

    from typing import get_args

    from tuber_studio.core.plugins import PluginDomain

    expected_domains = set(get_args(PluginDomain))
    assert set(runtime.plugins.domains()) == expected_domains

    channel_reg = runtime.plugins.get_registry("channel")
    assert channel_reg is not None
    for cid in BUILTIN_VISUAL_CHANNEL_PROFILES:
        plugin = channel_reg.get(cid)
        assert isinstance(plugin, ChannelPlugin)
        assert isinstance(plugin, BuiltinChannelPlugin)
        if cid.startswith("bilibili_"):
            assert isinstance(plugin, BilibiliChannelPlugin)

    all_resp = client.get("/api/v1/system/plugins").raise_for_status().json()
    assert set(all_resp["domains"]) == expected_domains
    channel_ids = {item["id"] for item in all_resp["plugins"] if item["domain"] == "channel"}
    infrastructure_ids = {"platform_bilibili", "platform_qq", "platform_weixin", "platform_telegram"}
    assert channel_ids == infrastructure_ids | set(BUILTIN_VISUAL_CHANNEL_PROFILES) | {"bilibili_video_publish", "qq", "qq_onebot", "telegram", "weixin", "weixin_ilink"}
    live_ids = {item["id"] for item in all_resp["plugins"] if item["domain"] == "live"}
    assert {"ambient_chat", "draw_and_guess", "turtle_soup", "roast_radio"} <= live_ids
    activity_ids = {item["id"] for item in all_resp["plugins"] if item["domain"] == "activity"}
    assert {"discovery", "interaction", "live"} <= activity_ids

    filtered = client.get("/api/v1/system/plugins?domain=channel").raise_for_status().json()
    assert {item["domain"] for item in filtered["plugins"]} == {"channel"}
    assert {item["domain"] for item in filtered["health"]} == {"channel"}

    bad_domain = client.get("/api/v1/system/plugins?domain=nonexistent")
    assert bad_domain.status_code == 404
    assert bad_domain.json()["code"] == "NOT_FOUND"

    profiles_resp = client.get("/api/v1/system/channels/profiles").raise_for_status().json()
    by_id = {item["channel_id"]: item for item in profiles_resp["profiles"]}
    assert set(by_id) == channel_ids - infrastructure_ids
    assert by_id["bilibili_dynamic"]["max_attachments"] == 9
    assert by_id["code_video"]["default_aspect_ratio"] == "16:9"

    # Pluggable third-party channel + fault isolation on broken channel plugin
    channel_reg.register(_CustomWechatPlugin())
    channel_reg.register(_BrokenChannelPlugin())
    malformed = _BrokenChannelPlugin()
    malformed.meta.id = "malformed_channel"
    malformed.visual_profile = lambda: {"channel_id": "malformed_channel", "private": "do not disclose"}
    channel_reg.register(malformed)
    isolated_profiles = client.get("/api/v1/system/channels/profiles").raise_for_status().json()
    isolated_ids = {item["channel_id"] for item in isolated_profiles["profiles"]}
    assert "wechat_oa" in isolated_ids
    assert "broken_channel" not in isolated_ids
    assert "malformed_channel" not in isolated_ids
    health_after = {
        h["plugin_id"]: h
        for h in client.get("/api/v1/system/plugins?domain=channel").raise_for_status().json()["health"]
    }
    assert health_after["broken_channel"]["status"] == "degraded"
    assert health_after["malformed_channel"]["status"] == "degraded"
    assert "do not disclose" not in repr(health_after)


def test_channel_replacement_and_disable_reach_visual_consumer(client_with_runtime, settings):
    from tuber_studio.persona.assets.visual_director import VisualDirector

    client, runtime = client_with_runtime
    _login(client, settings.admin_token)
    registry = runtime.plugins.get_registry("channel")
    assert registry is not None
    registry.register(_CustomWechatPlugin())
    director = VisualDirector(plugins=runtime.plugins)
    endpoint = "/api/v1/system/plugins/channel/wechat_oa"

    assert director.resolve_profile("wechat_oa").max_attachments == 9
    disabled = client.patch(endpoint, json={"enabled": False}).raise_for_status().json()
    assert disabled["health"]["status"] == "disabled"
    with pytest.raises(ValueError, match="Unknown visual channel profile"):
        director.resolve_profile("wechat_oa")

    registry.register(_CustomWechatPlugin(max_attachments=3), replace=True)
    assert not registry.is_enabled("wechat_oa")
    with pytest.raises(ValueError, match="Unknown visual channel profile"):
        director.resolve_profile("wechat_oa")

    enabled = client.patch(endpoint, json={"enabled": True}).raise_for_status().json()
    assert enabled["health"]["enabled"] is True
    assert director.resolve_profile("wechat_oa").max_attachments == 3
    profiles = client.get("/api/v1/system/channels/profiles").raise_for_status().json()["profiles"]
    by_id = {profile["channel_id"]: profile for profile in profiles}
    assert by_id["wechat_oa"]["max_attachments"] == 3
    assert by_id["bilibili_dynamic"]["max_attachments"] == 9


def test_patch_plugin_validates_config_schema_and_persists_state(client_with_runtime, settings):
    client, runtime = client_with_runtime
    _login(client, settings.admin_token)

    obs_reg = runtime.plugins.get_registry("observation")
    assert obs_reg is not None
    obs_reg.register(_SchemaConfigPlugin("obs_feed"))

    # Empty patch -> 400
    r_empty = client.patch("/api/v1/system/plugins/observation/obs_feed", json={})
    assert r_empty.status_code == 400
    assert r_empty.json()["code"] == "BAD_REQUEST"

    # Unknown domain / plugin -> 404
    assert (
        client.patch("/api/v1/system/plugins/missing_domain/obs_feed", json={"enabled": False}).status_code
        == 404
    )
    assert (
        client.patch("/api/v1/system/plugins/observation/missing_id", json={"enabled": False}).status_code
        == 404
    )

    # Invalid config_schema -> 400 without mutating enabled state
    r_bad_cfg = client.patch(
        "/api/v1/system/plugins/observation/obs_feed",
        json={"enabled": False, "config": {"interval_seconds": 3, "mode": "fast"}},
    )
    assert r_bad_cfg.status_code == 400
    assert r_bad_cfg.json()["code"] == "BAD_REQUEST"
    assert obs_reg.is_enabled("obs_feed") is True

    # Valid config + disable
    ok = (
        client.patch(
            "/api/v1/system/plugins/observation/obs_feed",
            json={"enabled": False, "config": {"interval_seconds": 60, "mode": "deep"}},
        )
        .raise_for_status()
        .json()
    )
    assert ok["meta"]["id"] == "obs_feed"
    assert ok["health"]["enabled"] is False
    assert ok["health"]["status"] == "disabled"
    assert ok["config"] == {"interval_seconds": 60, "mode": "deep"}
    assert obs_reg.is_enabled("obs_feed") is False
    assert obs_reg.get_config("obs_feed") == {"interval_seconds": 60, "mode": "deep"}


def test_patch_live_plugin_enforces_two_layer_mutex_validation(client_with_runtime, settings):
    client, runtime = client_with_runtime
    _login(client, settings.admin_token)

    # Normal live toggle works and persists through live_facade
    toggled = (
        client.patch("/api/v1/system/plugins/live/draw_and_guess", json={"enabled": False})
        .raise_for_status()
        .json()
    )
    assert toggled["health"]["enabled"] is False
    assert "draw_and_guess" not in runtime.live.plugin_registry.config().enabled_plugins

    # Layer 1 config-time conflicts_with -> 409 CONFLICT
    runtime.live.plugin_registry.register(_MutexLivePlugin("mutex_alpha"))
    runtime.live.plugin_registry.register(_MutexLivePlugin("mutex_beta", conflicts_with=["mutex_alpha"]))
    client.patch("/api/v1/system/plugins/live/mutex_alpha", json={"enabled": True}).raise_for_status()
    r_l1 = client.patch("/api/v1/system/plugins/live/mutex_beta", json={"enabled": True})
    assert r_l1.status_code == 409
    body_l1 = r_l1.json()
    assert body_l1["code"] == "CONFLICT"
    assert body_l1["details"]["conflicts"][0]["layer"] == "config"
    assert body_l1["details"]["conflicts"][0]["kind"] == "conflicts_with"

    # Layer 2 runtime exclusive_slots active conflict -> 409 CONFLICT
    runtime.live.plugin_registry.register(_MutexLivePlugin("runtime_slot_a", active=True))
    runtime.live.plugin_registry.register(_MutexLivePlugin("runtime_slot_b", active=True))
    r_l2 = client.patch("/api/v1/system/plugins/live/runtime_slot_a", json={"enabled": True})
    assert r_l2.status_code == 409
    body_l2 = r_l2.json()
    assert body_l2["code"] == "CONFLICT"
    assert any(
        c["layer"] == "runtime" and c["kind"] == "exclusive_slot" for c in body_l2["details"]["conflicts"]
    )


async def test_system_control_specs_plugins_read_toggle_and_t2_guard(client_with_runtime):
    _, runtime = client_with_runtime
    obs_reg = runtime.plugins.get_registry("observation")
    assert obs_reg is not None
    obs_reg.register(_SchemaConfigPlugin("safe_obs", t2=False))
    obs_reg.register(_SchemaConfigPlugin("secret_obs", t2=True))
    obs_reg.record_health(
        "safe_obs",
        "degraded",
        reason="upstream https://internal.example:8080/api error 192.168.1.10 Bearer secret123",
        last_error="sk-1234567890abcdef failed",
    )

    registry = ControlRegistry.for_runtime(runtime)
    audit = ControlAuditStore(runtime.store)
    engine = ControlPlaneEngine(registry, audit)
    sys_prov = SystemControlProvider()

    sys_targets = {spec.target: spec for spec in sys_prov.specs()}
    assert sys_targets["system.plugins"].risk_tier == "T0"
    assert sys_targets["system.plugins"].read_only is True
    assert sys_targets["system.plugin_toggle"].risk_tier == "T0"
    assert sys_targets["system.plugin_toggle"].allowed_scopes == ["persistent"]

    # Read-only system.plugins sanitizes URLs/IPs/secrets and cannot be mutated
    plugins_val = sys_prov.read_value(runtime, "system.plugins", scope="persistent")
    wire = str(plugins_val)
    assert "internal.example" not in wire
    assert "192.168.1.10" not in wire
    assert "secret123" not in wire
    assert "sk-1234567890abcdef" not in wire

    with pytest.raises(ValueError):
        engine.preview_batch(
            runtime,
            ControlBatch(
                scope="persistent",
                ops=[ControlOp(domain="system", target="system.plugins", value={"plugins": []})],
            ),
        )

    # Toggle via params and optimistic_scope_hash
    batch_disable = ControlBatch(
        scope="persistent",
        ops=[
            ControlOp(
                op_id="op-disable",
                domain="system",
                target="system.plugin_toggle",
                params={"domain": "channel", "plugin_id": "bilibili_dm", "enabled": False},
            )
        ],
    )
    preview = engine.preview_batch(runtime, batch_disable)
    assert preview.executable_ops
    assert preview.diffs[0].after == {"domain": "channel", "plugin_id": "bilibili_dm", "enabled": False}

    committed = await engine.commit_batch(
        runtime,
        batch_disable.model_copy(update={"optimistic_scope_hash": preview.optimistic_scope_hash}),
        request_id=str(uuid4()),
    )
    assert committed.status == "applied"
    assert runtime.plugins.get_registry("channel").is_enabled("bilibili_dm") is False

    # Toggle back via value
    batch_enable = ControlBatch(
        scope="persistent",
        ops=[
            ControlOp(
                op_id="op-enable",
                domain="system",
                target="system.plugin_toggle",
                value={"domain": "channel", "plugin_id": "bilibili_dm", "enabled": True},
            )
        ],
    )
    await engine.commit_batch(runtime, batch_enable, request_id=str(uuid4()))
    assert runtime.plugins.get_registry("channel").is_enabled("bilibili_dm") is True

    # Rejects non-persistent scope and unknown domain/plugin
    with pytest.raises(ValueError):
        engine.preview_batch(
            runtime,
            ControlBatch(
                scope="session",
                ops=[
                    ControlOp(
                        domain="system",
                        target="system.plugin_toggle",
                        value={"domain": "channel", "plugin_id": "bilibili_dm", "enabled": False},
                    )
                ],
            ),
        )
    with pytest.raises(ValueError):
        engine.preview_batch(
            runtime,
            ControlBatch(
                scope="persistent",
                ops=[
                    ControlOp(
                        domain="system",
                        target="system.plugin_toggle",
                        value={"domain": "unknown_domain", "plugin_id": "x", "enabled": False},
                    )
                ],
            ),
        )

    # Live mutex conflict rejected cleanly
    runtime.live.plugin_registry.register(_MutexLivePlugin("ctrl_alpha"))
    runtime.live.plugin_registry.register(_MutexLivePlugin("ctrl_beta", conflicts_with=["ctrl_alpha"]))
    await engine.commit_batch(
        runtime,
        ControlBatch(
            scope="persistent",
            ops=[
                ControlOp(
                    domain="system",
                    target="system.plugin_toggle",
                    value={"domain": "live", "plugin_id": "ctrl_alpha", "enabled": True},
                )
            ],
        ),
        request_id=str(uuid4()),
    )
    with pytest.raises(ValueError, match="互斥"):
        engine.preview_batch(
            runtime,
            ControlBatch(
                scope="persistent",
                ops=[
                    ControlOp(
                        domain="system",
                        target="system.plugin_toggle",
                        value={"domain": "live", "plugin_id": "ctrl_beta", "enabled": True},
                    )
                ],
            ),
        )

    # T2 flags blocked both via payload risk_tier marker and plugin capability marker
    t2_payload_preview = engine.preview_batch(
        runtime,
        ControlBatch(
            scope="persistent",
            ops=[
                ControlOp(
                    op_id="op-t2-flag",
                    domain="system",
                    target="system.plugin_toggle",
                    params={
                        "domain": "observation",
                        "plugin_id": "safe_obs",
                        "enabled": False,
                        "risk_tier": "T2",
                    },
                )
            ],
        ),
    )
    assert len(t2_payload_preview.blocked_t2_ops) == 1
    assert t2_payload_preview.executable_ops == []

    with pytest.raises(PermissionError):
        engine.preview_batch(
            runtime,
            ControlBatch(
                scope="persistent",
                ops=[
                    ControlOp(
                        domain="system",
                        target="system.plugin_toggle",
                        value={"domain": "observation", "plugin_id": "secret_obs", "enabled": False},
                    )
                ],
            ),
        )


def test_platform_toggle_retains_preferences_and_blocks_existing_work(client_with_runtime, settings):
    client, runtime = client_with_runtime
    _login(client, settings.admin_token)
    endpoint = "/api/v1/system/plugins"
    platform = endpoint + "/channel/platform_bilibili"
    registry = runtime.plugins.get_registry("channel")
    check = runtime.operations.channel_guard("comments")
    before = client.get(endpoint).raise_for_status().json()
    parent = next(s for s in before["states"] if s["plugin_id"] == "platform_bilibili")
    assert parent["risk_tier"] == "T1"
    assert "channel.bilibili_dm" in parent["impact"]
    assert client.patch(platform, json={"enabled": False}).status_code == 409
    assert registry.is_enabled("bilibili_dm")
    sends = runtime.browsing.sends
    scope = ("example", "sample", 1)
    with runtime.store.db as db:
        for key in ("queued", "in_doubt"):
            sends.stage(db, "comments", key, scope, 0, approval="approved")
        db.execute("UPDATE operation_send_details SET blocked='reconciliation' WHERE source_id='in_doubt'")
    assert client.patch(platform, json={"enabled": False, "expected_revision": before["revision"]}).status_code == 409
    refreshed = client.get(endpoint).raise_for_status().json()
    preview = next(s for s in refreshed["states"] if s["plugin_id"] == "platform_bilibili")
    assert preview["pending_operations"] == ["comments/queued"]
    client.patch(platform, json={"enabled": False, "expected_revision": refreshed["revision"]}).raise_for_status()
    assert not registry.is_enabled("bilibili_dm")
    assert registry.preferred("bilibili_dm")
    assert registry.read_visual_profile("bilibili_comment") is None
    with pytest.raises(ValueError):
        registry.resolve_visual_profile("bilibili_comment")
    with pytest.raises(ValueError):
        runtime.operation_images._channel_profile("comment")
    assert runtime.operation_images._channel_profile("video_asset").channel_id == "code_video"
    blocked = client.post("/api/v1/operations/account/bilibili/login")
    assert blocked.status_code in {400, 409, 422}
    assert registry.read_visual_profile("owner_chat")
    for key in ("comments", "messages", "dynamics", "comment_likes", "video_coins", "browsing"):
        with pytest.raises(ValueError, match="插件已停用"):
            runtime.operations.assert_allowed(channel=key, automatic=False, account_id="example", character={})
    with runtime.store.db as db:
        assert not sends.stage(db, "comments", "late", scope, 0, approval="approved")
    assert client.patch(platform, json={"enabled": True, "expected_revision": before["revision"]}).status_code == 409
    summary = SystemControlProvider().read_value(runtime, "system.plugins")
    child = next(s for s in summary["states"] if s["plugin_id"] == "bilibili_dm")
    assert child["preferred"] and not child["effective"] and "父级已停用" in child["blocked_by"]
    client.patch(endpoint + "/channel/bilibili_dm", json={"enabled": False}).raise_for_status()
    revision = client.get(endpoint).json()["revision"]
    client.patch(platform, json={"enabled": True, "expected_revision": revision}).raise_for_status()
    assert not registry.is_enabled("bilibili_dm") and registry.is_enabled("bilibili_comment")
    with pytest.raises(ValueError, match="授权已变化"):
        check()
    details = runtime.store.all("SELECT * FROM operation_send_details ORDER BY source_id")
    assert [(d["blocked"], d["approval"]) for d in details] == [("reconciliation", "approved"), ("review", None)]
    assert runtime.live.plugin_registry.get("draw_and_guess") is not None


def test_t2_child_protects_parent_even_if_child_off(client_with_runtime, settings):
    client, runtime = client_with_runtime
    _login(client, settings.admin_token)
    reg = runtime.plugins.get_registry("observation")
    reg.register(_SchemaConfigPlugin("critical", t2=True), parent="channel.platform_qq")
    reg.set_enabled("critical", False)
    url = "/api/v1/system/plugins"
    view = client.get(url).json()
    parent = next(s for s in view["states"] if s["plugin_id"] == "platform_qq")
    assert parent["risk_tier"] == "T2"
    resp = client.patch(url + "/channel/platform_qq", json={"enabled": False, "expected_revision": view["revision"]})
    assert resp.status_code == 403
    assert runtime.plugins.enabled("channel.platform_qq")


async def test_plugin_config_chat_workbench_sse_readback_and_restart(client_with_runtime, settings):
    from tuber_studio.agent.control.service import ControlService
    from tuber_studio.agent.observations.registry import (
        ObservationPluginRegistry,
        register_builtin_observation_plugins,
    )

    client, runtime = client_with_runtime
    _login(client, settings.admin_token)
    controls = ControlService.for_runtime(runtime)
    queue = asyncio.Queue()
    controls.updates.subscribe(queue)
    url = "/api/v1/system/plugins"
    target = "bilibili_sightings"
    key = {"domain": "observation", "plugin_id": target}
    endpoint = url + "/observation/" + target
    view = client.get(url).json()
    plugin = next(m for m in view["plugins"] if m["id"] == target)
    assert plugin["config_schema"]["properties"]["watched_limit"]["default"] == 8
    before = view["revision"]
    payload = {"config": {"watched_limit": 19}, "expected_revision": before}
    assert client.patch(endpoint, json=payload).raise_for_status().json()["config"] == payload["config"]
    event = queue.get_nowait()
    controls.updates.unsubscribe(queue)
    assert event["event"] == "control_updated" and "system" in event["payload"]["domains"]
    audit = controls.audit.get_batch(event["payload"]["batch_id"])
    assert audit["status"] == "applied" and audit["max_risk_tier"] == "T1"
    assert client.patch(endpoint, json=payload).status_code == 409
    chat = SystemControlProvider(runtime).read_value(runtime, "system.plugins")
    state = next(s for s in chat["states"] if s["plugin_id"] == target)
    assert state["config"] == payload["config"]
    config = {"watched_limit": 7, "followup_limit": 23}
    command = ControlOp(domain="system", target="system.plugin_toggle", value=key | {"config": config})
    batch = ControlBatch(scope="persistent", ops=[command])
    preview = controls.engine.preview_batch(runtime, batch)
    assert preview.diffs[0].risk_tier == "T1" and preview.diffs[0].after["config"] == config
    result = await controls.engine.commit_batch(runtime, batch, request_id=uuid4().hex)
    assert result.status == "applied"
    after = client.get(url + "?domain=observation").json()
    assert next(s for s in after["states"] if s["plugin_id"] == target)["config"] == config
    reloaded = ObservationPluginRegistry(store=runtime.store)
    register_builtin_observation_plugins(reloaded)
    assert reloaded.get_config(target) == config
    invalid = client.patch(endpoint, json={"config": {"watched_limit": 51}, "enabled": False})
    assert invalid.status_code == 400 and reloaded.is_enabled(target)


def test_private_schema_and_config_never_projected(client_with_runtime, settings):
    client, runtime = client_with_runtime
    _login(client, settings.admin_token)
    reg = runtime.plugins.get_registry("observation")
    source = _SchemaConfigPlugin("private")
    source.meta.config_schema["properties"]["api_key"] = {"type": "string", "default": "never-project"}
    reg.register(source)
    reg.set_config("private", {"api_key": "never-project"})
    reg.record_health("private", "degraded", reason="Bearer never-project")
    url = "/api/v1/system/plugins"
    response = client.get(url)
    assert "never-project" not in response.text
    state = next(s for s in response.json()["states"] if s["plugin_id"] == "private")
    assert state["risk_tier"] == "T2" and state["config"] == {}
    assert "never-project" not in str(SystemControlProvider(runtime).read_value(runtime, "system.plugins"))
    assert client.patch(url + "/observation/private", json={"enabled": True}).status_code == 403


def test_chat_plugin_command_uses_existing_confirmation_and_reads_back_workbench(client_with_runtime, settings):
    client, runtime = client_with_runtime
    _login(client, settings.admin_token)
    chat = "/api/v1/agent/chat"

    def command(message):
        rid = str(uuid4())
        response = client.post(chat, json={"request_id": rid, "message": message}).raise_for_status().json()
        return rid, response

    assert "platform_bilibili" in command("/插件 channel")[1]["reply_text"]
    key = "channel.platform_bilibili"
    rid, preview = command("/插件 停用 " + key)
    assert runtime.plugins.enabled(key)
    assert preview["card"]["type"] == "control_confirmation"
    diff = preview["card"]["data"]["diffs"][0]
    assert "channel.bilibili_comment" in diff["after"]["impact"]
    confirmation = client.post(chat + f"/turns/{rid}/control-confirm", json={"selected_op_ids": [diff["op_id"]]})
    assert confirmation.raise_for_status().json()["card"]["type"] == "control_receipt"
    assert not runtime.plugins.enabled(key)
    assert "父级已停用" in command("/插件 channel.bilibili_comment")[1]["reply_text"]
    url = "/api/v1/system/plugins"
    revision = client.get(url).json()["revision"]
    client.patch(url + "/channel/platform_bilibili", json={"enabled": True, "expected_revision": revision}).raise_for_status()
    assert "生效中" in command("/插件 channel.bilibili_comment")[1]["reply_text"]


async def test_manual_read_stops_on_disabled_or_changed_channel_grant(client_with_runtime, monkeypatch):
    client, runtime = client_with_runtime
    state = client.app.state
    registry = runtime.plugins.get_registry("channel")
    reads = []

    async def fetch(*args):
        reads.append("comments")
        registry.set_enabled("platform_bilibili", False)
        registry.set_enabled("platform_bilibili", True)
        return {"items": [], "video_id": "example"}

    class Messages:
        async def sessions(self):
            reads.append("messages")
            registry.set_enabled("bilibili_dm", False)
            registry.set_enabled("bilibili_dm", True)
            return "example", []

    async def adapter():
        return Messages()

    monkeypatch.setattr(state.comments.account.adapter, "fetch", fetch)
    monkeypatch.setattr(state.messages, "_adapter", adapter)
    monkeypatch.setattr(state.messages, "injected", True)
    await state.messages.configure({"enabled": True})
    registry.set_enabled("platform_bilibili", False)
    with pytest.raises(ValueError, match="插件已停用"):
        await state.comments.fetch("example")
    with pytest.raises(ValueError, match="插件已停用"):
        await state.messages.sync()
    assert not reads
    registry.set_enabled("platform_bilibili", True)
    with pytest.raises(ValueError, match="授权已变化"):
        await state.comments.fetch("example")
    with pytest.raises(ValueError, match="授权已变化"):
        await state.messages.sync()
    assert reads == ["comments", "messages"]
