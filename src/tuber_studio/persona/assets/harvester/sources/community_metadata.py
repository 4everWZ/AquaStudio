"""Parse native community sticker catalogs as metadata, not asset authorization."""

from __future__ import annotations

from urllib.parse import urlsplit

from .....core.meme_plugins import MemeIndexEntry


def _text(value, limit=400):
    return str(value or "")[:limit] if isinstance(value, (str, int)) else ""


def _tags(value):
    return [_text(tag, 80) for tag in value[:32] if isinstance(tag, str) and tag.strip()] if isinstance(value, list) else []


def _url(value):
    url = _text(value, 2048)
    try:
        parsed = urlsplit(url)
        return url if parsed.scheme == "https" and parsed.hostname and not parsed.username else ""
    except ValueError:
        return ""


def native_inventory(payload, index_url):
    """Public catalog layouts expose useful descriptions but not per-image permission.

    Return None for the existing explicit entries format; never widen a declared
    asset license from collection-level metadata.
    """
    if not isinstance(payload, dict) or not isinstance(payload.get("stickers"), list):
        return None
    entries = payload["stickers"]
    if "site" in payload and "count" in payload and isinstance(payload.get("license"), dict):
        if type(payload.get("count")) is not int or payload["count"] != len(entries):
            raise ValueError("社区索引条目数与声明不符")
        inventory = {}
        notice = payload["license"]
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            original = _url(entry.get("original"))
            if not original:
                continue
            inventory[original] = MemeIndexEntry(
                external_ref=original, title=_text(entry.get("alt"), 200),
                source_url=_url(entry.get("page")) or index_url,
                credit=_text(entry.get("credit"), 500),
                tags=_tags(entry.get("tags")),
                notes={
                    "asset_url": original, "author": _text(entry.get("author"), 300),
                    "self_made": "yes" if entry.get("selfMade") is True else "",
                    "collection_notice": _text(notice.get("name"), 200),
                    "collection_notice_url": _url(notice.get("url")),
                    "collection_notice_detail": _text(notice.get("note"), 500),
                },
            )
        if len(inventory) != len(entries):
            raise ValueError("社区索引存在无效或重复原件标识")
        return list(inventory.values())
    if "kit" in payload and isinstance(payload.get("packs"), list) and isinstance(payload.get("attribution"), dict):
        attribution = payload["attribution"]
        inventory = {}
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            key = _text(entry.get("id"), 400)
            if not key:
                continue
            inventory[key] = MemeIndexEntry(
                external_ref=key, title=key, source_url=index_url,
                credit=_text(attribution.get("text") or attribution.get("author"), 500),
                tags=_tags(entry.get("tags")),
                notes={
                    "upstream_id": key, "pack": key.split("/", 1)[0],
                    "upstream_hash": _text(entry.get("hash"), 100),
                    **{k: _text(entry.get(k), 500) for k in ("emotion", "text", "use", "desc", "meme", "dir")},
                },
            )
        if len(inventory) != len(entries):
            raise ValueError("表情知识索引存在无效或重复条目标识")
        return list(inventory.values())
    return None
