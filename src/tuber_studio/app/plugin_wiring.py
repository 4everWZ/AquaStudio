"""L4 runtime plugin hub assembly across all L0 Everything Plugin domains."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from ..agent.chat.pictures import WorkbenchPictures
from ..agent.control.owner_command import OwnerSettingCommand
from ..agent.control.plugin_command import PluginCommand
from ..agent.control.resources import ResourceService
from ..agent.control.service import ControlService
from ..agent.control.t2_command import HighRiskSwitchCommand
from ..agent.control.updates import ControlUpdates
from ..agent.observations.campaigns import CampaignObservations
from ..agent.observations.registry import (
    ObservationPluginRegistry,
    register_builtin_observation_plugins,
)
from ..agent.observations.resource_changes import ResourceChanges
from ..agent.skills.comment_command import VideoCommentCommand
from ..agent.skills.creation.articles import Articles
from ..agent.skills.creation.factors import OpeningTrim, Timing
from ..agent.skills.creation.service import VideoEvolution
from ..agent.skills.creation.sources import (
    AudienceQuestions,
    CompletedWatch,
    CreatorBriefs,
    HighlightSources,
    PublicExperiences,
    PublicStories,
)
from ..agent.skills.resource_command import ResourceCommand
from ..agent.skills.video_activity import VideoActivityPlugin
from ..agent.skills.video_plugins import register_all_video_plugins
from ..agent.social.service import SocialService
from ..agent.social.tea_activity import TeaActivity
from ..agent.social.tea_board import TeaBoard
from ..agent.social.tea_command import TeaOwnerCommand
from ..agent.tasks.task_archive import TaskArchive
from ..core.activity import ActivityPlugin
from ..core.articles import ArticlePublisher
from ..core.backup_rotation import BackupStore
from ..core.channel_plugins import BUILTIN_VISUAL_CHANNEL_PROFILES, ChannelPluginRegistry, PlatformSwitch
from ..core.history_storage import HistoryStoragePlugin
from ..core.plugins import PluginDomain, PluginHub, PluginRegistry
from ..core.replay import HighlightSelector, ReplayMediaPlugin
from ..core.video_creation import VideoExperimentPlugin, VideoFeedbackPlugin, VideoTopicPlugin
from ..infra.backup_store import LocalBackupStore
from ..infra.inference.http_api import prepare_cold_service
from ..infra.media.creative_space import CreativeSpace
from ..infra.media.image_backends import register_builtin_image_backends
from ..infra.platforms import ChannelHost, packages, register_extensions
from ..infra.platforms.visual import BuiltinChannelPlugin
from ..live.plugins.registry import LivePluginRegistryAdapter
from ..live.replay.activity import HighlightActivity
from ..live.replay.extensions import LocalMedia
from ..live.replay.highlights import RepeatedTopic
from ..live.replay.service import ReplayService
from ..live.session.agenda import LiveActivityPlugin
from ..operations.agenda import DiscoveryActivityPlugin, InteractionActivityPlugin
from ..operations.campaigns import CampaignService
from ..operations.kernel.draft_archive import DraftArchive
from ..operations.kernel.event_archive import EventArchive
from ..operations.kernel.visit_archive import VisitArchive
from ..persona.assets.harvester.sources import register_builtin_meme_source_plugins
from ..persona.characters.editing import character_editor
from ..persona.characters.resource import CharacterResource
from ..persona.home import register_builtin_home
from ..persona.memory.observations import ObservationLedger
from .live_topics import public_roast_topics

_GENERIC_DOMAINS: tuple[PluginDomain, ...] = (
    "video_template",
    "video_media_slot",
    "video_audio_pack",
    "skill",
    "resource",
)


def _model_signals(runtime: Any) -> dict[str, Any]:
    """Read completed work from the current providers without probing or copying payloads."""
    omni = getattr(getattr(runtime, "settings", None), "data", {}).get("omni") or {}
    signals = {}
    for lane, field, providers in (
        ("foreground", "model", ("llm",)),
        ("text", "responses_model", ("chat_llm", "operation_llm")),
    ):
        if not omni.get(field):
            continue
        signal = signals[lane] = {}
        for name in providers:
            provider = getattr(runtime, name, None)
            if (getattr(provider, "config", None) or {}).get("model") != omni[field]:
                continue
            probe = getattr(runtime, "connection_probe", None) if name == "llm" else None
            if probe is not None and probe.done() and not probe.cancelled() and probe.exception() is None:
                result = probe.result()
                if isinstance(result, dict) and isinstance(result.get("available"), bool):
                    signal["reachable"] = result["available"]
            size = getattr(provider, "last_content_characters", None)
            tokens = (getattr(provider, "last_usage", None) or {}).get("prompt_tokens")
            if (
                getattr(provider, "last_finish_reason", None) == "stop"
                and type(size) is int
                and size > 0
                and type(tokens) is int
                and tokens > 0
            ):
                signal["generated"] = True
    return signals


def _runtime_snapshot(runtime: Any) -> dict[str, Any]:
    hub = getattr(runtime, "plugins", None)
    enabled_plugins: list[str] = []
    capability_keys = {f"task:{name}" for name in getattr(getattr(runtime, "tasks", None), "tools", {})}
    if hub is not None and callable(getattr(hub, "list_all_health", None)):
        health = hub.list_all_health()
        enabled_plugins = sorted(h.plugin_id for h in health if h.enabled)
        ready = {(h.domain, h.plugin_id) for h in health if h.enabled and h.status == "ready"}
        capability_keys.update(f"plugin:{m.domain}:{cap}" for m in hub.list_all_meta()
                               if (m.domain, m.id) in ready for cap in m.capabilities)
    skill = getattr(runtime, "remotion_skill", None)
    if skill is not None and "task:video_workspace" in capability_keys:
        video = skill.workspace_capabilities()
        if video["motion_graph"] and video["render_ready"] and video["editable_export"]:
            capability_keys.add("service:video_editable_motion")
    adapters: list[str] = ["studio"]
    if getattr(runtime, "browsing", None) is not None or getattr(runtime, "account", None) is not None:
        adapters.extend(p.platform for p in packages() if p.creator and hub and hub.enabled(p.parent))
    if getattr(runtime, "live", None) is not None:
        adapters.append("live")
    return {
        "enabled_plugins": enabled_plugins,
        "capability_keys": sorted(capability_keys),
        "mounted_adapters": adapters,
        "model_signals": _model_signals(runtime),
    }


def wire_media_services(runtime):
    runtime.creative_space = CreativeSpace(runtime)
    if images := getattr(runtime, "operation_images", None):
        images.creative_space = runtime.creative_space
    runtime.replays = ReplayService(runtime)
    runtime.video_evolution = VideoEvolution(runtime)
    runtime.articles = Articles(runtime)
    runtime.social = SocialService(runtime)
    runtime.resources = ResourceService(runtime, command_id=ResourceCommand.meta.id)

    async def character_changed(character_id: str):
        ControlUpdates.for_runtime(runtime).notify(domains=["persona"], scope="persistent")

    character_editor(runtime).on_change = character_changed

    def roast_topics():
        registry = runtime.live.plugin_registry
        if registry.get("roast_radio") is None or "roast_radio" not in registry.config().enabled_plugins:
            return None, []
        return public_roast_topics(runtime)

    runtime.live.roast_radio.bind_public_topics(roast_topics)


def backup_registry(root, store=None) -> PluginRegistry[BackupStore]:
    registry = PluginRegistry("backup_store", store=store, track_grants=True)
    if root:
        registry.register(LocalBackupStore(Path(root)))
    return registry


def history_registry(store=None) -> PluginRegistry[HistoryStoragePlugin]:
    registry = PluginRegistry("history_storage", store=store, track_grants=True)
    for plugin in (TaskArchive(), EventArchive(), VisitArchive(), DraftArchive()):
        registry.register(plugin)
    return registry


def _mount_channels(registry, host):
    """Only expose a platform after validating the entire channel graph in isolation."""
    mounted = []
    for package in packages():
        pending = ChannelPluginRegistry(store=registry.store)
        try:
            root = pending.register(PlatformSwitch(package.platform, package.label))
            package.channels(pending, host, package.parent)
            graph = PluginHub()
            graph.register_registry("channel", pending)
            children = {m.id for m in graph.dependents(root.key)}
            if any(m.id != root.id and m.id not in children or registry.get(m.id) is not None
                   for m in pending.list_meta()):
                raise ValueError("unbound or duplicate channel")
            if any(not pending.get(key) for key in (package.operation_channels or {}).values()):
                raise ValueError("missing channel")
        except Exception as exc:
            registry.record_health(f"platform_{package.platform}", "degraded", reason="平台装配失败",
                                   last_error=type(exc).__name__, enabled=False)
            continue
        for meta in pending.list_meta():
            registry.register(pending.get(meta.id), parent=meta.parent)
        mounted.append(package)
    return mounted


def build_runtime_plugin_hub(runtime: Any) -> PluginHub:
    """Build and populate the unified L0 PluginHub for a Runtime instance."""
    store = getattr(runtime, "store", None)
    hub = PluginHub()
    hub.register_registry("history_storage", history_registry(store))
    hub.register_registry("backup_store", backup_registry(os.environ.get("TUBER_BACKUP_ROOT"), store))
    channel_registry = ChannelPluginRegistry(store=store)
    host = ChannelHost(
        adapter=lambda: getattr(getattr(runtime, "browsing", None), "adapter", None),
        notices=lambda account: runtime.browsing.inbox_runner.activity_feed.campaign_notices(account),
        read=lambda: getattr(getattr(runtime, "browsing", None), "_read", None),
        article_client=lambda: getattr(getattr(runtime, "account", None), "article_client", None),
        store=store,
    )
    for profile in BUILTIN_VISUAL_CHANNEL_PROFILES.values():
        if profile.platform in {"studio", "video"}:
            channel_registry.register(BuiltinChannelPlugin(profile))
    mounted = _mount_channels(channel_registry, host)
    provider = next((p for p in mounted if p.creator), None)
    hub.register_registry("channel", channel_registry)
    operations = getattr(runtime, "operations", None)
    if callable(getattr(operations, "bind_channel_plugins", None)):
        channels = {k: v for p in mounted for k, v in (p.operation_channels or {}).items()}
        operations.bind_channel_plugins(channel_registry, channels)

        def withdraw_pending(db, disabled):
            sends = getattr(getattr(runtime, "browsing", None), "sends", None)
            if sends:
                sends.withdraw_channels(db, {channel for channel, key in channels.items() if key in disabled})

        def pending_operations():
            sends = getattr(getattr(runtime, "browsing", None), "sends", None)
            if not callable(getattr(sends, "pending_channels", None)):
                return {}
            result = {}
            for logical, channel, identity in sends.pending_channels(store.db, channels):
                result.setdefault(channels[logical], []).append(f"{channel}/{identity}")
            return {key: sorted(values) for key, values in result.items()}

        channel_registry.pending_operations = pending_operations
        channel_registry.on_disabled = withdraw_pending

    activities: PluginRegistry[ActivityPlugin] = PluginRegistry("activity", store=store)
    for activity in ((DiscoveryActivityPlugin, InteractionActivityPlugin) if provider else ()):
        activities.register(activity(runtime), parent=provider.parent)
    activities.register(LiveActivityPlugin(runtime))
    if getattr(store, "db", None) is not None:
        activities.register(VideoActivityPlugin(runtime))
        activities.register(HighlightActivity(runtime))
        runtime.teahouse = TeaBoard(runtime)
        activities.register(TeaActivity(runtime, runtime.teahouse))
    topics: PluginRegistry[VideoTopicPlugin] = PluginRegistry("video_topic", store=store)
    if getattr(store, "db", None) is not None:
        for source in (
            CreatorBriefs,
            HighlightSources,
            AudienceQuestions,
            CompletedWatch,
            PublicExperiences,
            PublicStories,
        ):
            topics.register(source(runtime))
    hub.register_registry("video_topic", topics)
    publishers: PluginRegistry[ArticlePublisher] = PluginRegistry("article_publisher", store=store)
    feedback: PluginRegistry[VideoFeedbackPlugin] = PluginRegistry("video_feedback", store=store)
    hub.register_registry("article_publisher", publishers)
    hub.register_registry("video_feedback", feedback)
    for package in mounted:
        for registry, factory in ((publishers, package.articles), (feedback, package.feedback)):
            if factory:
                try:
                    registry.register(factory(host), parent=package.parent)
                except Exception as exc:
                    registry.record_health(package.platform, "degraded", reason="扩展装配失败",
                                           last_error=type(exc).__name__, enabled=False)
    comparisons: PluginRegistry[VideoExperimentPlugin] = PluginRegistry("video_experiment", store=store)
    for experiment in (Timing(), OpeningTrim()):
        comparisons.register(experiment)
    hub.register_registry("video_experiment", comparisons)
    media: PluginRegistry[ReplayMediaPlugin] = PluginRegistry("replay_media", store=store)
    media.register(LocalMedia())
    hub.register_registry("replay_media", media)
    highlights: PluginRegistry[HighlightSelector] = PluginRegistry("highlight_selector", store=store)
    highlights.register(RepeatedTopic())
    hub.register_registry("highlight_selector", highlights)
    hub.register_registry("activity", activities)

    ledger = (
        ObservationLedger(store) if store is not None and getattr(store, "db", None) is not None else None
    )
    runtime.observation_ledger = ledger
    observation_registry = ObservationPluginRegistry(store=store)
    register_builtin_observation_plugins(
        observation_registry,
        sightings_parent=provider.parent if provider else None,
        include_sightings=provider is not None,
        ledger=ledger,
        store=store,
        browsing_provider=lambda: getattr(runtime, "browsing", None),
        settings=getattr(runtime, "settings", None),
        runtime_snapshot_provider=lambda: _runtime_snapshot(runtime),
        image_trials_provider=lambda: runtime.operation_images.trials,
    )
    observation_registry.register(ResourceChanges(runtime))
    if ledger is not None:
        runtime.campaigns = CampaignService(runtime, channel_registry, observation_registry)
        observation_registry.register(CampaignObservations(runtime.campaigns))
        heartbeat = getattr(runtime, "heartbeat", None)
        if heartbeat is not None:
            heartbeat.bus.subscribe("campaign_ready", runtime.campaigns.consume, consumer_id="campaign_decision")
    hub.register_registry("observation", observation_registry)

    meme_source_registry: PluginRegistry[Any] = PluginRegistry("meme_source", store=store)
    register_builtin_meme_source_plugins(
        meme_source_registry,
        mounted=mounted,
        browsing_provider=lambda: getattr(runtime, "browsing", None),
    )
    hub.register_registry("meme_source", meme_source_registry)

    image_backend_registry: PluginRegistry[Any] = PluginRegistry("image_backend", store=store)
    register_builtin_image_backends(
        image_backend_registry,
        prepare_resource=prepare_cold_service,
        settings=getattr(runtime, "settings", None),
    )
    hub.register_registry("image_backend", image_backend_registry)

    for domain in _GENERIC_DOMAINS:
        hub.register_registry(domain, PluginRegistry(
            domain, store=store, track_grants=domain in {"skill", "resource"},
        ))
    hub.get_registry("skill").register(VideoCommentCommand(runtime))
    hub.get_registry("skill").register(OwnerSettingCommand(runtime))
    hub.get_registry("skill").register(PluginCommand(runtime))
    hub.get_registry("skill").register(WorkbenchPictures(runtime))
    hub.get_registry("skill").register(HighRiskSwitchCommand(runtime))
    if getattr(runtime, "teahouse", None) is not None:
        hub.get_registry("skill").register(TeaOwnerCommand(runtime, lambda: ControlService.for_runtime(runtime)))
    if getattr(store, "db", None) is not None:
        hub.get_registry("resource").register(CharacterResource(runtime))
        register_builtin_home(runtime, hub)
        hub.get_registry("skill").register(ResourceCommand(runtime))

    assets_root = getattr(getattr(runtime, "settings", None), "root", None)
    register_all_video_plugins(hub, assets_root=assets_root, store=store)

    op_images = getattr(runtime, "operation_images", None)
    if op_images is not None:
        op_images.plugins = hub

    live_session = getattr(runtime, "live", None)
    live_plugins = getattr(live_session, "plugin_registry", None) or getattr(live_session, "plugins", None)
    if live_plugins is not None:
        hub.register_adapter(
            "live",
            LivePluginRegistryAdapter(
                live_plugins,
                host_provider=lambda: getattr(runtime, "live", None),
            ),
        )

    register_extensions(hub)
    return hub
