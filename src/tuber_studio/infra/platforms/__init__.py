"""Public factory contracts for trusted, bundled platform packages."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from importlib import import_module

from tuber_studio.core.channel_plugins import INVALID_VISUAL_PACKAGES
from tuber_studio.core.plugin_manifests import bundled_manifests

from .local import LocalAccount, unavailable


@dataclass(frozen=True)
class ChannelHost:
    adapter: Callable
    notices: Callable
    read: Callable
    article_client: Callable
    store: object


@dataclass(frozen=True)
class CreatorServices:
    """Stateless factories and parsers. Account objects and grants stay per runtime."""

    account: Callable = LocalAccount
    account_stats: Callable = lambda *args, **kwargs: None
    graph: Callable = lambda store: None
    cached_account_actor: Callable = lambda *args: dict(platform="studio", account_uid=None, account_display_name=None, account_bio=None)
    signature: Callable = lambda creds: None
    reader: Callable = unavailable
    public_discussion_url: Callable = lambda *args, **kwargs: None
    profile_cache_key: str = ""
    comment_href: Callable = lambda *args, **kwargs: None
    record_comment_capability_restriction: Callable = unavailable
    account_comment_capabilities: Callable = lambda *args, **kwargs: {}
    comment_image_url: Callable = lambda *args, **kwargs: None
    sample_comment_image: Callable = unavailable
    comment_adapter: type | tuple = ()
    without_article_links: Callable = unavailable
    dm_history_kind: Callable = unavailable
    message_sequence: Callable = unavailable
    message_time: Callable = unavailable
    parse_dm_history_row: Callable = unavailable
    messages: Callable = unavailable
    historical_dm_kind: Callable = unavailable
    validate_text: Callable = unavailable
    read_dynamic_caption: Callable = unavailable
    inline_video_ids: Callable = lambda *args: set()
    video_link_id: Callable = lambda *args, **kwargs: None
    edit_dynamic_caption: Callable = unavailable
    publish_image: Callable = unavailable
    publish_text: Callable = unavailable
    image_path: Callable = unavailable
    upload_image: Callable = unavailable
    space_uid: Callable = lambda *args, **kwargs: None


@dataclass(frozen=True)
class Package:
    platform: str
    label: str
    channels: Callable
    creator: CreatorServices | None = None
    operation_channels: dict[str, str] | None = None
    articles: Callable | None = None
    feedback: Callable | None = None
    meme_sources: Callable | None = None
    sightings: Callable | None = None

    @property
    def parent(self):
        return f"channel.platform_{self.platform}"


@cache
def _discover():
    """Load only shipped Python packages, never a path or import specified by the manifest."""
    manifests, errors = bundled_manifests()
    result, standalone, failures = [], [], list(errors)
    for meta in manifests:
        identity = meta["id"]
        try:
            if identity in INVALID_VISUAL_PACKAGES:
                raise ValueError("invalid visual channels")
            register = import_module(f"tuber_studio.plugins.{identity}.backend").register
            if "domain" in meta:
                standalone.append((identity, meta["domain"], register))
                continue
            package = register()
            if not isinstance(package, Package) or not callable(package.channels):
                raise TypeError("invalid package registration")
            if package.platform != meta.get("platform", identity):
                raise ValueError("platform identity mismatch")
            if any(p.platform == package.platform or (p.creator and package.creator) for p in result):
                raise ValueError("duplicate platform or creator provider")
            result.append(package)
        except Exception as exc:
            failures.append((identity, type(exc).__name__))
            logging.getLogger(__name__).warning("Extension %s unavailable (%s)", identity, type(exc).__name__)
    return tuple(result), tuple(standalone), tuple(failures)


def packages() -> tuple[Package, ...]:
    return _discover()[0]


def register_extensions(hub):
    """Build each single-capability plugin per runtime after the built-in registries exist."""
    from tuber_studio.core.plugins import PluginRegistry

    _, standalone, failures = _discover()
    channels = hub.get_registry("channel")
    for key, error in failures:
        channels.record_health(key, "degraded", reason="插件装配失败", last_error=error, enabled=False)
    pending = {}
    for identity, domain, factory in standalone:
        registry = hub.get_registry(domain) if isinstance(domain, str) else None
        try:
            if not isinstance(registry, PluginRegistry):
                raise ValueError("unsupported extension domain")
            plugin = factory()
            if plugin.meta.id != identity or plugin.meta.domain != domain:
                raise ValueError("manifest does not match plugin metadata")
            if registry.get(identity) is not None:
                raise ValueError("duplicate plugin identity")
            pending[plugin.meta.key] = (registry, plugin, plugin.meta.dependencies)
        except Exception as exc:
            target = registry if isinstance(registry, PluginRegistry) else channels
            if target.get(identity) is None:
                target.record_health(identity, "degraded", reason="插件装配失败", last_error=type(exc).__name__, enabled=False)

    # Factory order is a filesystem detail. A missing dependency fails only its consumers.
    while pending:
        ready = [key for key, (_, _, deps) in pending.items() if pending.keys().isdisjoint(deps)]
        if not ready:
            for registry, plugin, _ in pending.values():
                registry.record_health(plugin.meta.id, "degraded", reason="插件依赖环或上游循环", enabled=False)
            break
        for key in ready:
            registry, plugin, _ = pending.pop(key)
            try:
                registry.register(plugin)
            except Exception as exc:
                if registry.get(plugin.meta.id) is None:
                    registry.record_health(plugin.meta.id, "degraded", reason="插件装配失败",
                                           last_error=type(exc).__name__, enabled=False)


_LOCAL = CreatorServices()


def creator() -> CreatorServices:
    return next((p.creator for p in packages() if p.creator), _LOCAL)
