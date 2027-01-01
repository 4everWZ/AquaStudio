"""Revision lifecycle with actual authorized CC0 files and real decoded bytes.
The HTTP server response is an isolated upstream snapshot replay, not a live external update.
"""

import hashlib
import io
from pathlib import Path

import pytest
from PIL import Image

from tests.support.approved_meme_sources import LICENSE, authentic
from tuber_studio.persona.assets.gallery_search import shortlist
from tuber_studio.persona.assets.harvester import MemeHarvester
from tuber_studio.persona.assets.memes import MemeCatalog


async def test_actual_approved_assets_incremental_revision_withdrawal_and_retag(settings, store, monkeypatch):
    a, ar = authentic(
        "archive-laptop-rage.webp",
        60,
        "对着电脑抓狂",
        "鲸角色对电脑发脾气",
        "angry",
        ["电脑抓狂", "电脑", "报错"],
    )
    b, br = authentic("archive-flowers.webp", 62, "花花", "鲸角色拿着花", "cheerful", ["送花", "花", "祝愿"])
    c, cr = authentic("archive-blanket.webp", 64, "被窝", "鲸角色窝在被窝里", "idle", ["被窝", "困", "晚安"])
    data = {a["path"]: ar, b["path"]: br, c["path"]: cr}
    state = {"entries": [a], "version": "1"}
    downloads = []

    async def fetch(url, *, headers=None, max_bytes):
        if url.endswith("manifest.json"):
            if (headers or {}).get("If-None-Match") == state["version"]:
                return {"status_code": 304, "etag": state["version"], "content": b"", "url": url}
            import json

            return {
                "status_code": 200,
                "etag": state["version"],
                "content": json.dumps({"entries": state["entries"]}, ensure_ascii=False).encode(),
                "url": url,
            }
        filename = url.rsplit("/", 1)[1]
        downloads.append(filename)
        return {"status_code": 200, "etag": "", "content": data[filename], "url": url}

    # Actual source plugin, native ImageInspector, catalog persistence/FTS; no external model/network.
    catalog = MemeCatalog(settings, store)
    harvester = MemeHarvester(settings, store, catalog=catalog, visual_provider=None)
    monkeypatch.setattr(harvester, "_safe_fetch_bytes", fetch)
    source = harvester.add_source(
        dict(
            kind="remote_feed",
            target_kind="manifest",
            name="CC0 己核原件清单",
            url="https://owner-verified.example/manifest.json",
            license_name="CC0 1.0",
            license_url=LICENSE,
            auto_approve=True,
            tag_mode="trust_manifest",
            source_author="1cyberlangke1",
        )
    )
    sid = source["source_id"]
    assert source["license_url"] == LICENSE
    with pytest.raises(ValueError, match="出处"):
        harvester.update_source(sid, {"license_url": "file:///private/license"})
    first = await harvester.sync_source(sid)
    assert first["auto_approved"] == 1 and first["revision_delta"] == {
        "added": 1,
        "changed": 0,
        "withdrawn": 0,
        "revoked_assets": 0,
    }
    assert downloads == [a["path"]]
    listed = catalog.list("whale")
    assert len(listed) == 1
    first_id = listed[0]["asset_id"]
    assert listed[0]["action_group"] == a["action_group"]
    assert catalog.read(first_id, "whale")["content"] == ar
    state.update(version="broken", entries=[{"title": "temporary incomplete item"}])
    bad = await harvester.sync_source(sid)
    assert bad["status"] == "error" and catalog.read(first_id, "whale")["content"] == ar
    state.update(version="1", entries=[a])
    same = await harvester.sync_source(sid)
    assert same["status"] == "not_modified" and downloads == [a["path"]]
    missing = dict(c)
    missing.pop("action_group")
    duplicate = {**a, "id": "duplicate-a"}
    state.update(
        version="2", entries=[{**a, "description": "上游新增标签描述，原图与许可不变"}, b, duplicate, missing]
    )
    second = await harvester.sync_source(sid)
    assert second["auto_approved"] == 1 and second["pending_vision"] == 1
    assert (
        downloads.count(a["path"]) == 1
    )  # known original SHA alias and metadata-only revision do not reread original bytes
    assert downloads.count(b["path"]) == downloads.count(c["path"]) == 1
    listing = catalog.list("whale")
    assert len(listing) == 2
    assert first_id in {item["asset_id"] for item in listing}
    by_title = {item["title"]: item for item in listing}
    assert by_title["花花"]["usage_scope"] == "interaction_only"
    assert shortlist(listing, "送花祝你开心", {}, store=store)[0]["asset_id"] == by_title["花花"]["asset_id"]
    catalog.record_usage(
        first_id, account_id="a", character_id="whale", channel="qq", session_key="s", receipt_key="used-a"
    )
    assert first_id not in {
        item["asset_id"]
        for item in shortlist(
            listing,
            "电脑报错抓狂",
            {},
            store=store,
            account_id="a",
            character_id="whale",
            channel="qq",
            session_key="s",
        )
    }
    disputed = {**b, "license": {"name": "版权保留", "url": "https://example.org/changed"}}
    # The new revision removes A, changes B's declared license, completes C metadata.
    wrong_author = {**b, "id": "different-author", "author": "unverified-author"}
    state.update(version="3", entries=[disputed, c, wrong_author])
    before = len(downloads)
    third = await harvester.sync_source(sid)
    assert third["auto_approved"] == 1 and third["permission_unverified"] == 2
    source_readback = harvester.list_sources()["items"][0]["revision_delta"]
    assert source_readback["permission_unverified"] == 2 and source_readback["tracked"] == 3
    assert third["revision_delta"] == {"added": 1, "changed": 2, "withdrawn": 2, "revoked_assets": 2}
    assert downloads[before:] == [c["path"]]
    assert not store.one("SELECT 1 FROM meme_harvest_queue WHERE subscription_id=?", (sid,))
    current = catalog.list("whale")
    assert [item["title"] for item in current] == ["被窝"]
    assert catalog.read(current[0]["asset_id"], "whale")["content"] == cr
    assert not {first_id, by_title["花花"]["asset_id"]} & {
        i["asset_id"] for i in shortlist(current, "电脑报错送花", {}, store=store)
    }
    assert all(
        row["access"]["status"] == "revoked"
        for row in catalog.management("whale")
        if row["asset_id"] in (first_id, by_title["花花"]["asset_id"])
    )
    harvester.update_source(sid, {"enabled": False})
    assert not catalog.list("whale")
    assert (await harvester.sync_source(sid))["status"] == "disabled"


async def test_git_blob_exact_original_and_truncated_snapshot_does_not_withdraw(settings, store, monkeypatch):
    import json

    a, raw = authentic(
        "archive-laptop-rage.webp", 60, "对着电脑抓狂", "鲸角色对电脑发脾气", "angry", ["电脑抓狂"]
    )
    digest = hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest()
    # Verify the actual integrity rule against decoded existing licensed bytes.
    from tuber_studio.core.meme_plugins import MemeCandidate
    from tuber_studio.persona.assets.harvester.dispatch import check_integrity

    item = MemeCandidate(
        source_plugin_id="github_tree", source_url=a["source"], extra={"declared_git_blob_sha": digest}
    )
    check_integrity(item, raw)
    with pytest.raises(ValueError, match="blob SHA"):
        check_integrity(item, raw + b"x")
    from tuber_studio.persona.assets.harvester.sources.github_tree import GitHubTreeSourcePlugin

    async def fetch(url, **kwargs):
        return dict(
            status_code=200,
            etag="",
            url=url,
            content=json.dumps({"sha": "new", "truncated": True, "tree": []}).encode(),
        )

    plugin = GitHubTreeSourcePlugin(fetch_bytes=fetch)
    with pytest.raises(ValueError, match="不完整"):
        await plugin.pull({"url": "https://github.com/owner/repo/tree/main/memes"})


async def test_approved_animation_preserves_all_frames_and_action_tags(settings, store, monkeypatch):
    """The default original fixture is authored locally; acceptance may use the reviewed genuine GIF."""
    import json
    import os

    from PIL import ImageDraw

    from tuber_studio.persona.assets.harvester.vlm_screener import _sample_frames_bounded

    actual = os.getenv("AQUA_REVIEWED_ANIMATION")
    if actual:
        raw = Path(actual).read_bytes()
        known = json.loads(Path(os.environ["AQUA_REVIEWED_ANIMATION_META"]).read_text(encoding="utf-8"))
        assert hashlib.sha256(raw).hexdigest() == known["sha256"]
        entry = {
            k: known[k]
            for k in (
                "title",
                "emotions",
                "tags",
                "description",
                "caption_text",
                "usage_triggers",
                "meme_style",
                "action_description",
                "emotion_progression",
                "interaction_direction",
                "relationship_context",
                "action_group",
                "meme_reference",
                "avoid_context",
                "standalone_response",
                "usage_scope",
                "license",
                "sha256",
            )
        }
        entry.update(
            author=known["source"]["author"],
            source=known["source"]["url"],
            revision=known["source"]["revision"],
        )
    else:
        imgs = []
        for y in (40, 25, 40):
            im = Image.new("RGB", (128, 128), "#eeeedc")
            draw = ImageDraw.Draw(im)
            draw.ellipse((40, y, 86, y + 46), fill="#446688")
            imgs.append(im)
        buf = io.BytesIO()
        imgs[0].save(
            buf, format="GIF", save_all=True, append_images=imgs[1:], duration=[90, 170, 120], loop=0
        )
        raw = buf.getvalue()
        entry = dict(
            title="蓝球跳起",
            emotions=["cheerful"],
            tags=["蓝球", "跳起", "落地"],
            description="蓝球跳起后落地",
            caption_text="",
            usage_triggers=["跳跃庆祝"],
            meme_style="gif_motion",
            action_description="蓝球从地面跳起后落回",
            emotion_progression="平静到跃起再落回",
            interaction_direction="独立反应",
            relationship_context="轻松聊天",
            action_group="跳起庆祝",
            meme_reference="无特定梗",
            avoid_context="严肃技术答复",
            standalone_response="yes",
            usage_scope="interaction_only",
            license={"name": "本测试原创素材", "url": "https://example.org/owned-test"},
            sha256=hashlib.sha256(raw).hexdigest(),
            author="原创测试作者",
            source="https://example.org/owned-test/motion.gif",
            revision="owned-1",
        )
    entry.update(id="animation", path="animation.gif")
    state = {"version": "1", "entries": [entry]}
    downloads = []

    async def fetch(url, *, headers=None, max_bytes):
        if url.endswith("manifest.json"):
            return {
                "status_code": 200,
                "etag": state["version"],
                "content": json.dumps({"entries": state["entries"]}, ensure_ascii=False).encode(),
                "url": url,
            }
        downloads.append(url)
        return {"status_code": 200, "etag": "", "content": raw, "url": url}

    catalog = MemeCatalog(settings, store)
    harvester = MemeHarvester(settings, store, catalog=catalog, visual_provider=None)
    monkeypatch.setattr(harvester, "_safe_fetch_bytes", fetch)
    src = harvester.add_source(
        dict(
            kind="remote_feed",
            target_kind="manifest",
            name="逐帧已核准动图",
            url="https://owner-verified.example/animation/manifest.json",
            license_name=entry["license"]["name"],
            license_url=entry["license"]["url"],
            tag_mode="trust_manifest",
            auto_approve=True,
        )
    )
    sid = src["source_id"]
    result = await harvester.sync_source(sid)
    assert result["auto_approved"] == 1
    asset = catalog.list("whale")[0]
    assert asset["animated"] and asset["frames"] > 1
    assert (
        asset["action_group"] == entry["action_group"]
        and asset["emotion_progression"] == entry["emotion_progression"]
    )
    assert catalog.read(asset["asset_id"], "whale")["content"] == raw
    with Image.open(io.BytesIO(raw)) as im:
        assert im.n_frames == asset["frames"]
    samples = _sample_frames_bounded(raw, max_frames=3)
    assert len(samples) == 3 and [f["time_ms"] for f in samples] == sorted({f["time_ms"] for f in samples})
    assert samples[0]["time_ms"] == 0 and samples[-1]["time_ms"] > 0
    catalog.record_usage(
        asset["asset_id"],
        account_id="a",
        character_id="whale",
        channel="qq",
        session_key="s",
        receipt_key="used-animation",
    )
    assert not shortlist(
        [asset],
        entry["title"],
        {},
        store=store,
        account_id="a",
        character_id="whale",
        channel="qq",
        session_key="s",
    )
    state.update(version="2", entries=[entry, {**entry, "id": "same-animation"}])
    second = await harvester.sync_source(sid)
    assert second["auto_approved"] == 0 and len(downloads) == 1 and len(catalog.list("whale")) == 1
    harvester.delete_source(sid)
    assert not catalog.list("whale")
