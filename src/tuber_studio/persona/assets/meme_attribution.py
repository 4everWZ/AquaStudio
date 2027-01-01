"""Compute recipient-visible credit for registered works that require attribution."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from ...core.channel_plugins import VisualChannelProfile


def requires_credit(asset: Mapping[str, Any]) -> bool:
    license_name = str((asset.get("license") or {}).get("name") or "").casefold().replace("-", " ")
    # The active gallery's author-share terms and CC BY families explicitly require credit.
    return any(mark in license_name for mark in ("cc by", "署名", "保留作者", "attribution"))


def _source_link(value: Any) -> str:
    url = str(value or "").strip()
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("需署名素材缺少可公开引用的来源")
    if any(ch.isspace() for ch in url):
        raise ValueError("素材来源链接无效")
    return url


def delivery_credit(profile: VisualChannelProfile | None, asset: Mapping[str, Any]) -> str:
    """External media cannot use attribution-required work without proven credit transport."""
    if not requires_credit(asset) or (profile is not None and profile.platform == "studio"):
        return ""
    if profile is None or not profile.supports_meme_credit:
        raise ValueError("当前渠道未提供接收者可见的图片署名能力，请使用其他表情或文字")
    source, license_info = asset.get("source") or {}, asset.get("license") or {}
    author = " ".join(str(source.get("author") or "").split())
    if not author:
        raise ValueError("需署名素材缺少作者")
    url, license_url = _source_link(source.get("url")), _source_link(license_info.get("url"))
    if urlsplit(url).hostname == "kiriyuki.com" and author == "可以叫我云大人 / 雾雪":
        # The pinned author's GIF license specifically requests BOTH the author link and website.
        credit = "图源：" + author + "｜https://space.bilibili.com/103739 ｜https://kiriyuki.com"
    else:
        extra = ""
        if author == "PC2005-cloud/dsh-pet contributors":
            extra = "（角色原型：上善无形、ZipZipPipe）"
        elif author == "YunYueSama":
            extra = "（项目整理/衍生，原始角色设计：上善无形、ZipZipPipe）"
            author = "Copyright (c) 2026 YunYueSama"
        credit = f"图源：{author}{extra}｜{url}｜完整许可：{license_url}"
    # Telegram caption limit is 1024 characters. Never truncate a credit/link.
    if len(credit) > 1024:
        raise ValueError("完整素材署名超出当前媒体投递限制")
    return credit


def attribution_allowed(profile: VisualChannelProfile | None, asset: Mapping[str, Any]) -> bool:
    try:
        delivery_credit(profile, asset)
    except ValueError:
        return False
    return True
