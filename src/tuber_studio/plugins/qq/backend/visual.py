"""QQ media references from a verified native attachment; never follow URLs in message text."""
import hashlib
import hmac
import json
from urllib.parse import urlsplit

from tuber_studio.core.models import MAX_MEME_BYTES
from tuber_studio.core.social import InboundVisual, VisualInput
from tuber_studio.infra.platforms.social_http import download_media, required


def image_url(value):
    if not isinstance(value, str) or not 0 < len(value) <= 8192 or any(ord(c) <= 32 for c in value) or "\\" in value:
        return ""
    if value.startswith("//"):
        value = "https:" + value
    parts = urlsplit(value)
    if parts.scheme != "https" or parts.fragment:
        return ""
    if parts.netloc == "multimedia.nt.qq.com.cn" and parts.path == "/download":
        return value
    if parts.netloc == "qqbot.ugcimg.cn" and parts.path.startswith("/"):
        return value
    return ""


def native_visuals(attachments):
    views, sources = [], []
    if not isinstance(attachments, list):
        return views, sources
    for item in attachments[:4]:
        if not isinstance(item, dict):
            continue
        mime = item.get("content_type")
        if mime not in {"image", "image/png", "image/jpeg", "image/gif", "image/webp"}:
            continue
        url = image_url(item.get("url"))
        views.append(InboundVisual(kind="animation" if mime == "image/gif" else "image", readable=bool(url)))
        sources.append({"url": url} if url else {})
    return views, sources


def stamp(session, context):
    return hmac.new(required(session, "secret").encode(), b"qq-image-v1\0" + json.dumps([
        required(session, "app_id"), context["peer"], context["group"], context["msg_id"], context["msg_idx"],
        context["visual_sources"],
    ], sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(), hashlib.sha256).hexdigest()


async def read_visual(transport, session, context, index):
    if not hmac.compare_digest(required(context, "visual_proof"), stamp(session, context)):
        raise ValueError("QQ 图片来源无法核实")
    url = image_url(context["visual_sources"][index].get("url"))
    if not url:
        raise ValueError("QQ 未提供可用图片文件")
    return VisualInput(content=await download_media(transport, url, limit=MAX_MEME_BYTES))
