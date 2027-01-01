"""Choose a transport representation without changing the registered meme identity."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from typing import Any

from PIL import Image

from ...core.channel_plugins import VisualChannelProfile
from ...core.models import MAX_MEME_BYTES
from ...infra.media.image_representation import static_webp_dimensions
from .meme_attribution import attribution_allowed, delivery_credit
from .meme_inspection import MAX_PIXELS


@dataclass(frozen=True)
class MemeRepresentation:
    mime: str
    content: bytes
    delivery_sha256: str | None = None
    source_mime: str | None = None
    credit: str = ""


def _permitted(profile: VisualChannelProfile, mime: str, size: int, with_text: bool | None) -> bool:
    forms = (True, False) if with_text is None else (with_text,)
    return any(profile.allows_image(mime, with_text=form, size=size) for form in forms)


def delivery_mime(profile: VisualChannelProfile, asset: Mapping[str, Any]) -> str | None:
    """Cheap source eligibility; native delivery preferred, actual PNG size checked later."""
    mime, size = asset["mime_type"], asset["bytes"]
    if not attribution_allowed(profile, asset):
        return None
    if (asset["usage_scope"] not in profile.allowed_meme_scopes or not 0 < size <= MAX_MEME_BYTES
            or (asset.get("animated") and mime != "image/gif")):
        return None
    if mime in profile.allowed_mimes:
        return mime if _permitted(profile, mime, size, None) else None
    if (mime == "image/webp" and not asset.get("animated") and asset.get("frames", 1) == 1
            and _permitted(profile, "image/png", 0, None)):
        return "image/png"
    return None


def prepare_representation(profile: VisualChannelProfile, asset: Mapping[str, Any], content: bytes,
                           *, with_text: bool | None = None) -> MemeRepresentation:
    """Source bytes have already been checked against inventory by the audience-bound catalog read."""
    credit = delivery_credit(profile, asset)
    target = delivery_mime(profile, asset)
    if not target or len(content) != asset["bytes"]:
        raise ValueError("当前渠道或会话不支持此图片")
    if asset["mime_type"] == "image/webp":
        dimensions = static_webp_dimensions(content)
        if ((asset.get("width") and dimensions[0] != asset["width"])
                or (asset.get("height") and dimensions[1] != asset["height"])):
            raise ValueError("WebP 尺寸与登记不符")
    if target == asset["mime_type"]:
        if not _permitted(profile, target, len(content), with_text):
            raise ValueError("当前渠道或会话不支持此图片或图文组合")
        return MemeRepresentation(target, content, credit=credit)

    # Only decode static WebP for a PNG-capable destination. No frame extraction,
    # resampling, alpha flattening, or replacement of the stored source.
    try:
        with Image.open(BytesIO(content)) as im:
            if (im.format != "WEBP" or getattr(im, "n_frames", 1) != 1
                    or not 0 < im.width * im.height <= MAX_PIXELS
                    or (asset.get("width") and asset["width"] != im.width)
                    or (asset.get("height") and asset["height"] != im.height)):
                raise ValueError("原图不是已登记的静态 WebP")
            im.load()
            pixels = im.convert("RGBA" if "A" in im.getbands() else "RGB")
            buf = BytesIO()
            # Preserve decoded color samples and alpha; include only the color profile,
            # not arbitrary EXIF/XMP metadata, in the local transport representation.
            pixels.save(buf, format="PNG", **({"icc_profile": im.info["icc_profile"]} if im.info.get("icc_profile") else {}))
            data = buf.getvalue()
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError("静态 WebP 无法生成投递 PNG") from exc
    if not _permitted(profile, target, len(data), with_text):
        raise ValueError("静态 WebP 的无损 PNG 超过当前渠道限制或不支持图文组合")
    return MemeRepresentation(target, data, sha256(data).hexdigest(), "image/webp", credit)
