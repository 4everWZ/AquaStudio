"""Shared plugin governance for Workbench, Chat and linked owner controls."""

from __future__ import annotations

import re
from copy import deepcopy
from typing import Any
from uuid import uuid4

from ...core.channel_plugins import ChannelPluginRegistry
from ...core.control_plane import ControlBatch, ControlOp, RiskTier
from ...core.models import StrictModel, content_hash
from ...core.plugins import PluginDomain, PluginRegistry
from ...live.facade import live_facade
from .value_schema import _validate_against_schema

_URL_PATTERN = re.compile(r"https?://[^\s'\"<>]+", re.I)
_IP_PATTERN = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b")
_SECRET_PATTERN = re.compile(r"\b(?:sk-[A-Za-z0-9_-]{8,}|Bearer\s+[^\s]+)\b", re.I)


def _sanitize_text(value: Any, *, max_len: int = 200) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    cleaned = _URL_PATTERN.sub("[redacted-url]", cleaned)
    cleaned = _IP_PATTERN.sub("[redacted-ip]", cleaned)
    cleaned = _SECRET_PATTERN.sub("[redacted-secret]", cleaned)
    return cleaned[:max_len]


class PluginNotFoundError(LookupError):
    """Raised when a plugin domain or plugin id is not registered on runtime.plugins."""


class PluginConflictError(ValueError):
    """Raised when toggling or configuring a live plugin violates two-layer mutex rules."""

    def __init__(self, message: str, *, conflicts: list[dict[str, Any]] | None = None) -> None:
        super().__init__(message)
        self.conflicts = list(conflicts or [])


def _payload_has_t2_flag(payload: Any) -> bool:
    if not isinstance(payload, dict):
        return False
    risk_tier = payload.get("risk_tier")
    if isinstance(risk_tier, str) and risk_tier.strip().upper() == "T2":
        return True
    return bool(payload.get("t2") is True or payload.get("requires_t2") is True)


def _plugin_is_t2(meta: Any, plugin_obj: Any = None, payload: Any = None) -> bool:
    if _payload_has_t2_flag(payload):
        return True
    if meta is not None:
        meta_tier = getattr(meta, "risk_tier", None)
        if isinstance(meta_tier, str) and meta_tier.strip().upper() == "T2":
            return True
        caps = getattr(meta, "capabilities", ()) or ()
        if any(str(cap).strip().upper() in {"T2", "RISK_TIER:T2", "TIER:T2"} for cap in caps):
            return True
        schema = getattr(meta, "config_schema", None)
        if isinstance(schema, dict):
            for key in ("risk_tier", "x-risk-tier"):
                val = schema.get(key)
                if isinstance(val, str) and val.strip().upper() == "T2":
                    return True
    if plugin_obj is not None:
        obj_tier = getattr(plugin_obj, "risk_tier", None)
        if isinstance(obj_tier, str) and obj_tier.strip().upper() == "T2":
            return True
        if getattr(plugin_obj, "requires_t2", False) is True:
            return True
    return False


def _sanitized_plugins_summary(runtime: Any) -> dict[str, Any]:
    hub = getattr(runtime, "plugins", None)
    if hub is None:
        return {"domains": [], "plugins": [], "health": []}
    domains = [str(d) for d in hub.domains()]
    plugins: list[dict[str, Any]] = []
    for meta in hub.list_all_meta():
        dumped = meta.model_dump(mode="json") if hasattr(meta, "model_dump") else dict(meta)
        plugins.append(
            {
                "id": str(dumped.get("id") or ""),
                "domain": str(dumped.get("domain") or ""),
                "name": _sanitize_text(dumped.get("name"), max_len=120) or str(dumped.get("id") or ""),
                "version": str(dumped.get("version") or "1.0.0"),
                "description": _sanitize_text(dumped.get("description")) or "",
                "parent": meta.parent, "protocol_version": meta.protocol_version,
                "default_enabled": bool(dumped.get("default_enabled", True)),
                "requires": [str(r) for r in (dumped.get("requires") or [])],
                "capabilities": [str(c) for c in (dumped.get("capabilities") or [])],
                "origin": str(dumped.get("origin") or "builtin"),
            }
        )
    health: list[dict[str, Any]] = []
    for entry in hub.list_all_health():
        dumped = entry.model_dump(mode="json") if hasattr(entry, "model_dump") else dict(entry)
        health.append(
            {
                "plugin_id": str(dumped.get("plugin_id") or ""),
                "domain": str(dumped.get("domain") or ""),
                "enabled": bool(dumped.get("enabled", False)),
                "status": str(dumped.get("status") or "ready"),
                "reason": _sanitize_text(dumped.get("reason")) or "",
                "last_error": _sanitize_text(dumped.get("last_error")),
            }
        )
    states, revision = plugin_states(hub)
    return {"domains": domains, "plugins": plugins, "health": health,
            "states": [s.model_dump(mode="json") for s in states], "revision": revision}


def _extract_plugin_toggle_payload(
    value: Any,
    params: dict[str, Any] | None = None,
) -> tuple[str, str, bool | None, dict[str, Any]]:
    merged: dict[str, Any] = {}
    if isinstance(params, dict):
        merged.update(params)
    if value is not None:
        if not isinstance(value, dict):
            raise ValueError("system.plugin_toggle 参数须为对象")
        merged.update(value)
    raw_domain = merged.get("domain")
    raw_plugin_id = merged.get("plugin_id")
    enabled = merged.get("enabled")
    if not isinstance(raw_domain, str) or not raw_domain.strip():
        raise ValueError("system.plugin_toggle 缺少有效的 domain")
    if not isinstance(raw_plugin_id, str) or not raw_plugin_id.strip():
        raise ValueError("system.plugin_toggle 缺少有效的 plugin_id")
    if not isinstance(enabled, bool) and not (enabled is None and isinstance(merged.get("config"), dict)):
        raise ValueError("system.plugin_toggle 缺少布尔值 enabled")
    return raw_domain.strip(), raw_plugin_id.strip(), enabled, merged


def _build_live_candidate_config(
    live_registry: Any,
    plugin_id: str,
    *,
    enabled: bool | None = None,
    config: dict[str, Any] | None = None,
) -> Any:
    base = live_registry.base_config()
    enabled_list = list(base.enabled_plugins)
    rotation_pool = list(base.rotation_pool)
    active_slots = dict(base.active_slot_plugins)
    plugin_settings = deepcopy(dict(base.plugin_settings))
    if enabled is True:
        if plugin_id not in enabled_list:
            enabled_list.append(plugin_id)
    elif enabled is False:
        enabled_list = [pid for pid in enabled_list if pid != plugin_id]
        rotation_pool = [pid for pid in rotation_pool if pid != plugin_id]
        active_slots = {slot: pid for slot, pid in active_slots.items() if pid != plugin_id}
    if config is not None:
        plugin_settings[plugin_id] = deepcopy(config)
    return base.model_copy(
        update={
            "enabled_plugins": enabled_list,
            "rotation_pool": rotation_pool,
            "active_slot_plugins": active_slots,
            "plugin_settings": plugin_settings,
        }
    )


def _validate_live_candidate(runtime: Any, live_registry: Any, candidate: Any) -> None:
    if getattr(runtime, "live", None) is not None:
        validation = live_facade(runtime).validate_plugin_config(candidate)
    else:
        validation = live_registry.validate_configuration(candidate, host=None).model_dump()
    if not validation.get("valid"):
        conflicts = list(validation.get("conflicts") or [])
        reasons = "；".join(str(item.get("reason") or "") for item in conflicts if item.get("reason"))
        raise PluginConflictError(
            f"插件配置互斥校验失败: {reasons}" if reasons else "插件配置互斥校验失败",
            conflicts=conflicts,
        )


def apply_runtime_plugin_update(
    runtime: Any,
    domain: str,
    plugin_id: str,
    *,
    enabled: bool | None = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate and apply enabled/config updates for any plugin on runtime.plugins."""
    if enabled is None and config is None:
        raise ValueError("请至少提供 enabled 或 config 字段")
    hub = getattr(runtime, "plugins", None)
    if hub is None:
        raise PluginNotFoundError("插件中心未初始化")
    registry = hub.get_registry(domain)
    if registry is None:
        raise PluginNotFoundError(f"未知插件域: {domain}")

    meta = next((m for m in registry.list_meta() if m.id == plugin_id), None)
    if meta is None:
        raise PluginNotFoundError(f"未知插件: {domain}.{plugin_id}")

    if plugin_risk(hub, meta) == "T2":
        raise PermissionError(f"插件 {domain}.{plugin_id} 属于高风险 T2 配置，需在工作台手动操作")

    if config is not None:
        if not isinstance(config, dict):
            raise ValueError("Plugin config must be a dict")
        validate_config(meta, config)

    if domain == "live":
        live_registry = getattr(registry, "registry", None)
        if live_registry is not None and getattr(runtime, "live", None) is not None:
            candidate = _build_live_candidate_config(
                live_registry,
                plugin_id,
                enabled=enabled,
                config=config,
            )
            _validate_live_candidate(runtime, live_registry, candidate)
            live_facade(runtime).save_plugin_config(candidate, scope="persistent")
            if enabled is False:
                runtime_slots = getattr(live_registry, "_runtime_active_slots", None)
                if isinstance(runtime_slots, dict):
                    for slot, pid in list(runtime_slots.items()):
                        if pid == plugin_id:
                            runtime_slots.pop(slot, None)
        else:
            if enabled is not None:
                hub.set_enabled(domain, plugin_id, enabled)
            if config is not None:
                hub.set_config(domain, plugin_id, config)
    elif enabled is not None and config is not None and isinstance(registry, PluginRegistry):
        registry.set_enabled(plugin_id, enabled, config=config)
    elif enabled is not None:
        hub.set_enabled(domain, plugin_id, enabled)
    elif config is not None:
        hub.set_config(domain, plugin_id, config)

    if domain == "activity" and (agenda := getattr(runtime, "agenda", None)):
        agenda.wake()
    updated_meta = next((m for m in registry.list_meta() if m.id == plugin_id), meta)
    updated_health = next((h for h in registry.list_health() if h.plugin_id == plugin_id), None)
    updated_config = registry.get_config(plugin_id) if callable(getattr(registry, "get_config", None)) else {}
    return {
        "meta": updated_meta,
        "health": updated_health,
        "config": updated_config,
    }


class PluginState(StrictModel):
    domain: PluginDomain
    plugin_id: str
    preferred: bool
    config: dict[str, Any]
    effective: bool
    blocked_by: str | None
    risk_tier: RiskTier
    pending_operations: list[str]
    impact: list[str]
    revocations: list[str]
    settings_href: str | None


_PRIVATE_FIELD = re.compile(
    r"password|passwd|secret|token|cookie|credential|api.?key|private.?key|session.?id|authorization|"
    r"access.?key|refresh.?key|client.?key|bearer|webhook|密码|令牌|密钥|凭据", re.I,
)


def _restricted(value):
    if isinstance(value, dict):
        if value.get("writeOnly") or value.get("x-sensitive") or value.get("format") == "password":
            return True
        if value.get("x-risk-tier") == "T2" or _payload_has_t2_flag(value):
            return True
        return any(_PRIVATE_FIELD.search(str(k)) or _restricted(v) for k, v in value.items())
    if isinstance(value, list):
        return any(_restricted(v) for v in value)
    if isinstance(value, str):
        return bool(_SECRET_PATTERN.search(value) or _URL_PATTERN.search(value) or _PRIVATE_FIELD.search(value))
    return False


def public_meta(meta, risk):
    if risk == "T2" or _restricted(meta.config_schema):
        return meta.model_copy(update={"config_schema": {}})
    return meta


def public_health(entry):
    return entry.model_copy(update={
        "reason": _sanitize_text(entry.reason) or "",
        "last_error": _sanitize_text(entry.last_error),
    })


def public_config(meta, config, risk):
    fields = public_meta(meta, risk).config_schema.get("properties")
    if not isinstance(fields, dict):
        return {}
    return {k: v for k, v in config.items() if k in fields and not _restricted(v)}


def validate_config(meta, config):
    schema = meta.config_schema
    if _restricted(schema) or _restricted(config):
        raise PermissionError("敏感配置需通过专用授权入口修改")
    if not isinstance(config, dict) or not schema.get("properties"):
        raise ValueError("该插件未声明可编辑配置")
    _validate_against_schema(config, schema | {"additionalProperties": False}, title=meta.name)


def _protected(hub, meta):
    registry = hub.get_registry(meta.domain)
    plugin = registry.get(meta.id) if isinstance(registry, PluginRegistry) else None
    return _plugin_is_t2(meta, plugin) or _restricted(meta.config_schema)


def plugin_risk(hub, meta, affected=None):
    if _protected(hub, meta):
        return "T2"
    children = hub.dependents(meta.key) if affected is None else affected
    if any(_protected(hub, child) for child in children):
        return "T2"
    if children or set(meta.capabilities).intersection({"platform", "social"}):
        return "T1"
    return "T0"


def _binding(hub, meta):
    registry = hub.get_registry(meta.domain)
    if isinstance(registry, ChannelPluginRegistry) and "social" in meta.capabilities:
        return registry.binding(meta.id)
    return None


def toggle_preview(hub, meta, enabled, config=None):
    value = {"domain": meta.domain, "plugin_id": meta.id}
    if enabled is not None:
        value["enabled"] = enabled
    if config is not None:
        value["config"] = config
    children = hub.dependents(meta.key)
    if children:
        value["impact"] = [item.key for item in children]
    if enabled is False:
        channels = hub.get_registry("channel")
        if getattr(channels, "pending_operations", None):
            pending = channels.pending_operations()
            refs = [ref for child in (meta, *children) if child.domain == "channel" for ref in pending.get(child.id, ())]
            if refs:
                value["pending_operations"] = refs
    if enabled is False and (revoked := [m.key for m in (meta, *children) if _binding(hub, m)]):
        value["revocations"] = revoked
    return value


def plugin_states(hub, domain=None):
    """Compute a deterministic control revision without polling providers or exposing tokens."""
    metas = hub.list_all_meta()
    bindings = {m.key: _binding(hub, m) for m in metas}
    effective = {m.key: hub.enabled(m.key) for m in metas}
    children = {}
    for m in metas:
        for dep in m.dependencies:
            children.setdefault(dep, []).append(m)

    def descendants(key, found):
        for child in children.get(key, ()):
            if child.key not in found:
                found[child.key] = child
                descendants(child.key, found)
        return list(found.values())

    channels = hub.get_registry("channel")
    pending = channels.pending_operations() if getattr(channels, "pending_operations", None) else {}
    states, revision = [], [pending]
    for m in metas:
        reg = hub.get_registry(m.domain)
        if isinstance(reg, PluginRegistry):
            preferred = reg.preferred(m.id)
            generation = reg.generation(m.id)
        else:
            preferred = m.id in reg.registry.base_config().enabled_plugins if m.domain == "live" else effective[m.key]
            generation = 0
        config = reg.get_config(m.id) if callable(getattr(reg, "get_config", None)) else {}
        revision.append((m.key, m.version, m.dependencies, preferred, effective[m.key], generation, config, bindings[m.key]))
        if domain is not None and m.domain != domain:
            continue
        affected = descendants(m.key, {})
        reason = None
        if not preferred:
            reason = "已手动停用"
        elif m.parent and not effective.get(m.parent):
            reason = f"父级已停用 · {m.parent}"
        elif dep := next((dep for dep in m.dependencies if not effective.get(dep)), None):
            reason = f"依赖不可用 · {dep}"
        elif not effective[m.key]:
            reason = "当前场次未启用"
        elif "social" in m.capabilities and not (bindings[m.key] and bindings[m.key][1]):
            reason = "尚未连接或授权已失效"
        risk = plugin_risk(hub, m, affected)
        states.append(PluginState(
            domain=m.domain, plugin_id=m.id, preferred=preferred, effective=reason is None,
            blocked_by=reason, risk_tier=risk, config=public_config(m, config, risk),
            pending_operations=[ref for child in (m, *affected) if child.domain == "channel"
                                for ref in pending.get(child.id, ())],
            impact=[child.key for child in affected],
            revocations=[child.key for child in (m, *affected) if bindings[child.key]],
            settings_href=m.settings_href or ("#social" if "social" in m.capabilities else None),
        ))
    return states, content_hash(revision)


async def patch_plugin(controls, domain, plugin_id, *, enabled, config, expected_revision):
    """Serialise workbench edits with pending Chat approvals and read the committed state."""
    runtime = controls.runtime
    hub = runtime.plugins
    async with controls.lock:
        registry = hub.get_registry(domain)
        meta = hub.metadata(f"{domain}.{plugin_id}")
        if not registry or not meta:
            raise PluginNotFoundError(f"未知插件: {domain}.{plugin_id}")
        if enabled is None and config is None:
            raise ValueError("请至少提供 enabled 或 config 字段")
        states, revision = plugin_states(hub, domain)
        state = next(s for s in states if s.plugin_id == plugin_id)
        if (expected_revision is not None or "platform" in meta.capabilities) and revision != expected_revision:
            raise PluginConflictError("插件或授权已变化，请重新读取影响范围")
        if state.risk_tier == "T2":
            raise PermissionError("高风险配置需在专用入口修改")
        payload = {"domain": domain, "plugin_id": plugin_id}
        if enabled is not None:
            payload["enabled"] = enabled
        if config is not None:
            validate_config(meta, config)
            payload["config"] = config
        batch = ControlBatch(scope="persistent", ops=[
            ControlOp(domain="system", target="system.plugin_toggle", value=payload)
        ])
        receipt = await controls.engine.commit_batch(runtime, batch, request_id=uuid4().hex)
        controls.notify(["system", domain] if domain == "live" else ["system"], batch_id=receipt.batch_id)
        health = next(h for h in registry.list_health() if h.plugin_id == plugin_id)
        return {
            "meta": public_meta(meta, state.risk_tier),
            "health": public_health(health),
            "config": public_config(meta, registry.get_config(plugin_id), state.risk_tier),
        }
