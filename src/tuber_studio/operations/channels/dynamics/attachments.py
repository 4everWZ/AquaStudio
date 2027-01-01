"""Comment card rendering, source link extraction, and dynamic image queuing."""
import json
import time

from ....core.models import content_hash
from ....persona.assets.meme_attribution import delivery_credit
from ....persona.assets.visual_director import canonical_visual_channel_id
from ....persona.home.ledger import HomeConflict
from ....persona.home.models import HomeTarget
from ...kernel.draft_governance import protect_draft
from ..attachments import checked_image, image_scope, queue_image
from ..attachments.usage import dynamic_scope
from .comment_card import comment_card, render_comment_card
from .materials import public_card_sources, public_evidence_sources, public_source_links, source_links


class DynamicsAttachmentsMixin:
    def _original_supported(self, account, mime, size):
        registry = self.runtime.plugins.get_registry("channel")
        channel = canonical_visual_channel_id("dynamic")
        profile = registry and registry.read_visual_profile(channel, account_id=account, position="dynamic")
        return bool(profile and profile.channel_id == channel and profile.allows_image(mime, with_text=True, size=size))

    def _scene_supported(self, account, size):
        return self._original_supported(account, "image/png", size)

    def _scene_current(self, row):
        presentation = row.get("presentation") or {}
        if isinstance(presentation, str):
            presentation = json.loads(presentation) or {}
        if version := presentation.get("scene_version"):
            try:
                self.runtime.home.require_version(row["character_id"], "dynamic", version)
                if size := presentation.get("scene_bytes"):
                    return self._scene_supported(row["account_id"], size)
            except (ValueError, AttributeError):
                return False
        return True

    def _can_add_scene(self, row):
        return (row["status"] == "pending_review" and not row.get("attempted_at")
                and not row.get("illustration") and not row.get("meme_id") and not row.get("comment_card")
                and row["account_id"] == self._source_account() and self._valid_sources(row))

    def scene_targets(self):
        return [
            HomeTarget(id=str(row["id"]), title=row["content"][:64], revision=row["review_key"])
            for row in self.list_posts(status="pending_review") if self._can_add_scene(row)
        ]

    def add_scene(self, target, version, png):
        row = self._post(int(target.id))
        if not self._can_add_scene(row) or row["review_key"] != target.revision:
            raise HomeConflict("动态草稿或原始来源已变更，请重新选择")
        if not self._scene_supported(row["account_id"], len(png)):
            raise ValueError("当前账号不允许这张动态配图")
        presentation = (row.get("presentation") or {}) | {
            "image_choice": "manual", "scene_version": version, "scene_bytes": len(png),
        }
        with self.store._lock, self.store.db as db:
            db.execute("BEGIN IMMEDIATE")
            ref = self.runtime.home.cache_dynamic(image_scope("dynamics", row), version, png)
            if db.execute(
                "UPDATE dynamic_posts SET image_ref=?,presentation=?,updated_at=?,owner_reviewed=1 "
                "WHERE id=? AND updated_at=? AND status='pending_review' AND attempted_at IS NULL",
                (json.dumps(ref), json.dumps(presentation), time.time(), row["id"], row["updated_at"]),
            ).rowcount != 1:
                raise HomeConflict("草稿已有变化，请重新取景")
            protect_draft(db, "dynamics", row["id"])
        if browsing := getattr(self.runtime, "browsing", None):
            browsing.sends.withdraw("dynamics", row["id"])

    def _original_draft(self, post_id, review_key):
        row = self._post(post_id)
        role = self._character()
        if (not row["account_id"] or row["account_id"] != self._source_account()
                or (row["character_id"], row["character_version"]) != (role["id"], role["version"])
                or row["review_key"] != review_key):
            raise ValueError("请核对当前账号、角色及原稿版本")
        return row

    async def set_original_image(self, post_id, review_key, content, *, verify_owner):
        """Replace this unsubmitted draft's illustration with one owner-provided original."""
        verify_owner()
        row = self._original_draft(post_id, review_key)
        presentation = dict(row.get("presentation") or {})
        presentation.pop("scene_version", None)
        presentation.pop("scene_bytes", None)
        if (row["status"] not in {"pending_review", "approved", "publish_failed"}
                or row.get("attempted_at") or not self._valid_sources(row | {"presentation": presentation})):
            raise ValueError("仅当前未提交、来源仍有效的草稿可以附原图")
        images = self.runtime.operation_images.originals
        info = await images.inspect(content)
        if info["animated"] or not self._original_supported(row["account_id"], info["mime_type"], len(content)):
            raise ValueError("当前动态渠道不支持这张静态原图")
        verify_owner()
        current = self._original_draft(post_id, review_key)
        if not self._valid_sources(current | {"presentation": presentation}):
            raise ValueError("原稿来源已经变化")
        presentation["image_choice"] = "manual"
        with self.store._lock, self.store.db as db:
            db.execute("BEGIN IMMEDIATE")
            verify_owner()
            ref = images.save(db, image_scope("dynamics", row), content, info)
            if db.execute(
                "UPDATE dynamic_posts SET status='pending_review',image_ref=?,meme_id=NULL,presentation=?,"
                "updated_at=?,owner_reviewed=1,error=NULL WHERE id=? AND updated_at=? AND status=? "
                "AND attempted_at IS NULL",
                (json.dumps(ref), json.dumps(presentation), time.time(), row["id"], row["updated_at"], row["status"]),
            ).rowcount != 1:
                raise ValueError("草稿已有变化，请重新选择原图")
            protect_draft(db, "dynamics", row["id"])
        if self.memes:
            self.memes.release(f"dynamic-draft:{post_id}")
        if browsing := getattr(self.runtime, "browsing", None):
            browsing.sends.withdraw("dynamics", row["id"])
        return self._post(post_id)

    def generated_for_gallery(self, post_id, review_key, artifact_id):
        row = self._original_draft(post_id, review_key)
        ref = row.get("illustration") or {}
        if (set(ref) != {"artifact_id", "sha256"} or ref["artifact_id"] != artifact_id
                or row["status"] in {"rejected", "invalidated", "deferred", "retired"}
                or not self._valid_sources(row)):
            raise ValueError("原稿没有该可核验的公开生成图片")
        return self.runtime.operation_images.originals.generated(
            image_scope("dynamics", row), artifact_id, ref["sha256"], row["character_version"],
        )

    def _dynamic_asset(self, row, asset_id):
        asset = self.memes.require_usage(asset_id, **dynamic_scope(row))
        delivery_credit(None, asset)  # Source-required credit has no verified dynamic projection yet.
        if asset["usage_scope"] != "all_channels":
            raise ValueError("该表情仅限互动渠道（评论/私信），不能用于公开动态")
        if hub := getattr(self.runtime, "plugins", None):
            registry = hub.get_registry("channel")
            channel = canonical_visual_channel_id("dynamic")
            profile = registry and registry.read_visual_profile(
                channel, account_id=str(row["account_id"] or ""), position="dynamic",
            )
            if (not profile or profile.channel_id != channel or asset["usage_scope"] not in profile.allowed_meme_scopes
                    or not profile.allows_image(asset["mime_type"], with_text=True, size=asset["bytes"])):
                raise ValueError("当前账号或动态渠道不支持这张配图")
        return asset

    def _comment_card(self, sources, actor):
        browsing = getattr(self.runtime, "browsing", None)
        timezone = browsing.policy().get("business_timezone", "Asia/Taipei") if browsing else "Asia/Taipei"
        return comment_card(sources, store=self.store, actor=actor, timezone=timezone)

    def comment_card_image(self, post_id, page=0):
        post = self._post(post_id)
        card = post["comment_card"] or post.get("source_comment_card")
        if not card:
            raise ValueError("这条动态没有原评论图")
        return render_comment_card(card, page)

    @staticmethod
    def _selected_links(row, *, link_source_ids=None):
        selected = (
            link_source_ids
            if link_source_ids is not None
            else (row.get("presentation") or {}).get("link_source_ids")
        )
        if selected is not None:
            sources = public_evidence_sources(row["sources"], (row.get("presentation") or {}).get("points"))
            by_id = {source["id"]: source for source in sources}
            return list(dict.fromkeys(link for identity in selected if identity in by_id
                                      for link in source_links(by_id[identity])))
        if card := row.get("source_comment_card") or row.get("comment_card"):
            links = card["comments"] if card.get("legacy") else card["links"]
            return list(dict.fromkeys(item["url"] for item in links))
        return []

    @classmethod
    def _comment_links(cls, row, *, link_source_ids=None, caption=None):
        urls = cls._selected_links(row, link_source_ids=link_source_ids)
        return public_source_links(urls, caption=(row.get("content") or "") if caption is None else caption)

    def _publication_images(self, row):
        images = []
        if card := row["comment_card"]:
            images.extend(
                {"mime_type": "image/png", "content": render_comment_card(card, page)}
                for page in range(card.get("page_count", 1))
            )
        if row.get("illustration"):
            images.append(
                checked_image(
                    self.memes,
                    row["illustration"],
                    row["character_id"],
                    runtime=self.runtime,
                    scope=image_scope("dynamics", row),
                )
            )
        elif row.get("meme_id"):
            if not self.memes:
                raise ValueError("配图服务未连接，草稿已保存")
            images.append(self.memes.read(row["meme_id"], row["character_id"], audience=dynamic_scope(row)))
        for image in images:
            asset = image.get("asset") or {}
            if asset.get("source_kind") == "owner_upload" and not self._original_supported(
                row["account_id"], image["mime_type"], len(image["content"]),
            ):
                raise ValueError("当前渠道已不支持这张原图，草稿已保留")
            delivery_credit(None, asset)
        return images

    def _queue_image(self, post, candidate):
        # Only selected experiences may inform an illustration. Never forward
        # general editorial context, operator instructions or private memory.
        fields = ("id", "type", "text", "source_url", "fictional", "observed_at")
        public = [{key: source[key] for key in fields if key in source}
                  for source in public_card_sources(post["sources"], post.get("presentation"))]
        return queue_image(self.runtime, "dynamics", post, public, post["content"],
                           comment_card=content_hash(candidate) if candidate else None, require_choice=True)
