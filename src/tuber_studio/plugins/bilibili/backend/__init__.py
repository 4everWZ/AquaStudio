"""Bilibili extension. All platform clients are constructed per workspace."""

from tuber_studio.infra.platforms import CreatorServices, Package
from tuber_studio.plugins.bilibili.backend.account import (
    PROFILE_CACHE_KEY,
    BilibiliAccount,
    account_comment_capabilities,
    cached_account_actor,
    record_comment_capability_restriction,
    signature,
    space_uid,
)
from tuber_studio.plugins.bilibili.backend.account_stats import AccountStatusService
from tuber_studio.plugins.bilibili.backend.browsing import BrowsingAdapter
from tuber_studio.plugins.bilibili.backend.client import BilibiliAdapter
from tuber_studio.plugins.bilibili.backend.comments.comment_materials import (
    comment_image_url,
    sample_comment_image,
    without_article_links,
)
from tuber_studio.plugins.bilibili.backend.dynamics.dynamics import (
    edit_dynamic_caption,
    publish_image,
    publish_text,
    read_dynamic_caption,
    validate_text,
)
from tuber_studio.plugins.bilibili.backend.dynamics.images import bfs_image_path, upload_image
from tuber_studio.plugins.bilibili.backend.messaging.messages import (
    BilibiliMessagesAdapter,
    dm_history_kind,
    historical_dm_kind,
    message_sequence,
    message_time,
    parse_dm_history_row,
)
from tuber_studio.plugins.bilibili.backend.social_graph import SocialGraphStore
from tuber_studio.plugins.bilibili.backend.urls import (
    comment_href,
    inline_video_ids,
    public_discussion_url,
    video_link_id,
)

from .articles.article_publication import OfficialArticles
from .channel_plugin import register_builtin_channel_plugins
from .comments.bilibili_comments import BilibiliCommentsSourcePlugin
from .comments.bilibili_creator import BilibiliCreatorSourcePlugin
from .video.sightings import BilibiliSightingsPlugin
from .video.video_feedback import PublicVideoFeedback
from .video.video_publisher import BilibiliVideoPublisher


def _channels(registry, host, parent):
    from tuber_studio.core.channel_plugins import BUILTIN_VISUAL_CHANNEL_PROFILES
    registry.register(BilibiliVideoPublisher(), parent=parent)
    register_builtin_channel_plugins(
        profiles={k: v for k, v in BUILTIN_VISUAL_CHANNEL_PROFILES.items() if v.platform == "bilibili"},
        registry=registry, parent=parent, adapter_provider=host.adapter, notice_provider=host.notices,
        read_provider=host.read,
    )


def register():
    return Package(
        "bilibili", "哔哩哔哩", _channels,
        creator=CreatorServices(
            account=BilibiliAccount,
            account_stats=AccountStatusService,
            graph=SocialGraphStore,
            cached_account_actor=cached_account_actor,
            signature=signature,
            reader=BrowsingAdapter,
            public_discussion_url=public_discussion_url,
            profile_cache_key=PROFILE_CACHE_KEY,
            comment_href=comment_href,
            record_comment_capability_restriction=record_comment_capability_restriction,
            account_comment_capabilities=account_comment_capabilities,
            comment_image_url=comment_image_url,
            sample_comment_image=sample_comment_image,
            comment_adapter=BilibiliAdapter,
            without_article_links=without_article_links,
            dm_history_kind=dm_history_kind,
            message_sequence=message_sequence,
            message_time=message_time,
            parse_dm_history_row=parse_dm_history_row,
            messages=BilibiliMessagesAdapter,
            historical_dm_kind=historical_dm_kind,
            validate_text=validate_text,
            read_dynamic_caption=read_dynamic_caption,
            inline_video_ids=inline_video_ids,
            video_link_id=video_link_id,
            edit_dynamic_caption=edit_dynamic_caption,
            publish_image=publish_image,
            publish_text=publish_text,
            image_path=bfs_image_path,
            upload_image=upload_image,
            space_uid=space_uid,
        ),
        operation_channels={
            **dict.fromkeys(("comments", "comment_likes", "comment_dislikes"), "bilibili_comment"),
            **dict.fromkeys(("dynamics", "dynamic_likes"), "bilibili_dynamic"),
            **dict.fromkeys(("browsing", "video_likes", "video_dislikes",
                             "video_favorites", "video_coins"), "platform_bilibili"),
            "video_publish": "bilibili_video_publish",
            "messages": "bilibili_dm",
        },
        sightings=BilibiliSightingsPlugin,
        meme_sources=lambda provider: (
            BilibiliCreatorSourcePlugin(browsing_provider=provider), BilibiliCommentsSourcePlugin(),
        ),
        articles=lambda host: OfficialArticles(host.article_client),
        feedback=lambda host: PublicVideoFeedback(host.store),
    )
