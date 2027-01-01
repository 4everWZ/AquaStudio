"""The gallery owns bytes and cooldown. Account grants narrow the plugin's image profile."""

import json
import logging
import sqlite3

from ...core.drawing import DrawingScope
from ...core.models import content_hash
from ...core.social import SocialImage
from ...persona.assets.meme_attribution import delivery_credit
from ...persona.assets.meme_representation import delivery_mime, prepare_representation
from ...persona.assets.meme_selection import choice_fields, ranked_candidates
from .accounts import caps
from .models import SocialMediaOptions, SocialMeme
from .threads import require_scope


def preview(asset_id):
    return f"/api/v1/persona/memes/{asset_id}/preview"


def allowed_asset(profile, asset):
    return delivery_mime(profile, asset) is not None


def audience(t, character_id):
    return dict(
        channel=t["channel"], account_id=t["account_id"], character_id=character_id,
        session_key=t["id"], private=t["scope"] == "direct",
    )


class Media:
    def media_previews(self, t, rows):
        images = {
            json.loads(m["audit"]).get("meme_id") for m in rows if m["direction"] == "out" and m["audit"]
        }
        result = {}
        for image in images:
            if image:
                try:
                    self.runtime.pets.catalog.require_usage(image, **audience(t, self.runtime.character["id"]))
                except (ValueError, OSError):
                    continue
                result[image] = preview(image)
        for m in rows:
            if m["direction"] == "out" and (artifact := json.loads(m["audit"] or "{}").get("artifact_id")):
                try:
                    self.preview_creative(m["id"])
                except (ValueError, LookupError, OSError):
                    continue
                result[artifact] = f"/api/v1/operations/social/messages/{m['id']}/image"
        return result

    def creative_scope(self, t, source):
        return DrawingScope(account_id=t["account_id"], character_id=self.runtime.character["id"],
            channel=t["channel"], thread_id=t["id"], source_id=source, private=True)

    def preview_creative(self, mid):
        m = self.message(mid)
        t, a = self.conversation(m["thread"])
        if m["direction"] != "out" or m["grant"] != self.guard_key(t, a):
            raise ValueError("原创图片所属会话已变化")
        audit = json.loads(m["audit"] or "{}")
        if not audit.get("artifact_id") or not audit.get("creation_source"):
            raise ValueError("消息没有原创图片工件")
        return self.runtime.operation_images.creation.read(self.creative_scope(t, audit["creation_source"]),
            audit["artifact_id"], profile=self.image_profile(t, a), with_text=bool(m["text"]))

    def image_profile(self, t, a):
        require_scope(t, a)
        grants = set(caps(a).capabilities).intersection(json.loads(a["caps"]))
        if not any(kind + t["scope"] in grants for kind in ("gif_", "image_")):
            raise ValueError("未授权此会话使用图片")
        profile = self.registry.read_visual_profile(
            a["channel"], account_id=a["account_id"], position=t["scope"]
        )
        if not profile or profile.channel_id != a["channel"] or profile.platform != a["platform"]:
            raise ValueError("未核实渠道图片能力")
        mimes = [
            mime
            for mime in profile.allowed_mimes
            if ("gif_" if mime == "image/gif" else "image_") + t["scope"] in grants
            and any(profile.allows_image(mime, with_text=value) for value in (True, False))
        ]
        if not mimes:
            raise ValueError("此会话未开放图片格式")
        return profile.model_copy(update={"allowed_mimes": mimes})

    def media_options(self, t, a, context="", *, drafts=(), relationship=None):
        voice = self.can_send_voice(t, a)
        try:
            profile = self.image_profile(t, a)
        except ValueError:
            return SocialMediaOptions(can_send_voice=voice)
        catalog = self.runtime.pets.catalog
        character = self.runtime.character
        scope = audience(t, character["id"])
        eligible = [
            asset
            for asset in catalog.eligible(character, **scope)
            if not asset.get("missing") and allowed_asset(profile, asset)
        ]
        # Resolve only ranked static derivatives, not the whole gallery on every turn.
        # If a representation is oversized or unavailable, remove that asset and rank again.
        resolved = {}
        while True:
            ranked = ranked_candidates(
                eligible, "", context, character=character, store=self.store, audience=scope,
                interaction={
                    "relationship_stage": (relationship or {}).get("stage"),
                    "current_emotion": (relationship or {}).get("current_emotion"),
                },
            )
            # A later incoming message may change the ranking while the operator reviews an old draft.
            if drafts:
                selected = set(drafts) - {asset["asset_id"] for asset in ranked}
                ranked.extend(asset for asset in eligible if asset["asset_id"] in selected)
            failed = set()
            for item in ranked:
                aid = item["asset_id"]
                if aid not in resolved:
                    target = delivery_mime(profile, item)
                    try:
                        if target != item["mime_type"]:
                            data = catalog.read(aid, character, audience=scope)
                            target = prepare_representation(profile, data["asset"], data["content"]).mime
                        resolved[aid] = target
                    except (ValueError, OSError):
                        resolved[aid] = None
                if not resolved[aid]:
                    failed.add(aid)
            if not failed:
                break
            eligible = [asset for asset in eligible if asset["asset_id"] not in failed]
        return SocialMediaOptions(
            can_send_voice=voice,
            standalone=profile.supports_image_only,
            bundled=profile.supports_image_with_text,
            mimes=profile.allowed_mimes,
            candidates=[
                SocialMeme(
                    meme_id=item["asset_id"],
                    label=item["title"],
                    url=preview(item["asset_id"]),
                    mime=resolved[item["asset_id"]],
                    labels=choice_fields(item) | ({"delivery_credit": credit} if (credit := delivery_credit(profile, item)) else {}),
                )
                for item in ranked
            ],
        )

    def image_for_send(self, t, a, body):
        if body.artifact_id:
            draft = self.check_draft(t, a, body)
            audit = json.loads(draft["audit"] or "{}")
            data = self.runtime.operation_images.creation.read(self.creative_scope(t, audit["creation_source"]),
                body.artifact_id, profile=self.image_profile(t, a), with_text=bool(body.text))
            return SocialImage(artifact_id=body.artifact_id, mime=data["mime_type"], sha256=data["sha256"], content=data["content"])
        if not body.meme_id:
            return None
        profile = self.image_profile(t, a)
        character = self.runtime.character
        data = self.runtime.pets.catalog.read(body.meme_id, character, audience=audience(t, character["id"]))
        asset = data["asset"]
        representation = prepare_representation(profile, asset, data["content"], with_text=bool(body.text))
        return SocialImage(
            meme_id=body.meme_id, mime=representation.mime, sha256=asset["sha256"], content=representation.content,
            delivery_sha256=representation.delivery_sha256, source_mime=representation.source_mime,
            credit=representation.credit,
        )

    def record_image(self, t, packet, character_id, receipt, audit):
        if not packet.image or not packet.image.meme_id or not receipt:
            return
        try:
            self.runtime.pets.catalog.record_usage(
                packet.image.meme_id,
                **audience(t, character_id),
                receipt_key="social:" + content_hash([t["id"], receipt]),
                curation=json.loads(audit or "{}").get("curation"),
            )
        except (sqlite3.Error, ValueError):
            logging.getLogger(__name__).warning("图片已送达，未能登记表情使用记录")
