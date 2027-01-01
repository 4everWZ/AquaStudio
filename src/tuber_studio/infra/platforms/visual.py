"""Visual channels for studio-local and contributed profiles."""

from tuber_studio.core.channel_plugins import VisualChannelProfile
from tuber_studio.core.plugins import PluginHealth, PluginMeta

_CHANNEL_DISPLAY_NAMES: dict[str, tuple[str, str]] = {
    "owner_chat": ("号主对话", "工作室本地/网页与号主直接对话的图文展示渠道。"),
    "daily_digest": ("日常日报", "每日运营摘要与汇总播报展示渠道。"),
    "code_video": ("代码/技术视频", "面向视频成片产出的横屏视觉通道。"),
}


def _profile_capabilities(profile: VisualChannelProfile) -> list[str]:
    caps = [
        f"platform:{profile.platform}",
        f"latency:{profile.latency_budget}",
        f"delivery:{profile.delivery_style}",
        f"aspect:{profile.default_aspect_ratio}",
    ]
    if profile.deferred_generation_allowed:
        caps.append("deferred_generation")
    if profile.supports_comment_card:
        caps.append("comment_card")
    if profile.supports_evidence_plus_reaction:
        caps.append("evidence_plus_reaction")
    if profile.supports_generated_illustration:
        caps.append("generated_illustration")
    for feature in ("image_only", "image_with_text", "native_emoji", "like"):
        if getattr(profile, "supports_" + feature) and (not feature.startswith("image") or profile.max_attachments):
            caps.append(feature)
    return caps


class BuiltinChannelPlugin:
    """Generic L1 ChannelPlugin wrapping a declared VisualChannelProfile."""

    def __init__(
        self,
        profile: VisualChannelProfile,
        *,
        name: str | None = None,
        description: str | None = None,
        version: str = "1.0.0",
        default_enabled: bool = True,
    ) -> None:
        self._profile = profile.model_copy(deep=True)
        default_name, default_desc = _CHANNEL_DISPLAY_NAMES.get(
            self._profile.channel_id,
            (self._profile.channel_id, f"Visual channel plugin for {self._profile.platform}."),
        )
        self.meta = PluginMeta(
            id=self._profile.channel_id,
            domain="channel",
            name=name or default_name,
            version=version,
            description=description if description is not None else default_desc,
            default_enabled=default_enabled,
            requires=[],
            capabilities=_profile_capabilities(self._profile),
            origin="builtin",
        )

    def visual_profile(self) -> VisualChannelProfile:
        """Return a defensive copy of the channel's declared visual profile."""
        return self._profile.model_copy(deep=True)

    def health(self) -> PluginHealth:
        """Return nominal ready health snapshot for this channel plugin."""
        return PluginHealth(
            plugin_id=self.meta.id,
            domain="channel",
            enabled=True,
            status="ready",
            reason="",
        )
