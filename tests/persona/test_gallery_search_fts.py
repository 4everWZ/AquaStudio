"""Tests for MemeCatalog label extensions, FTS5 gallery search, lexical fallback, and usage cooldown."""

from __future__ import annotations

import io
import time

import pytest
from PIL import Image, ImageDraw

from tuber_studio.persona.assets.gallery_search import (
    GalleryFtsIndex,
    model_fields,
    shortlist,
)
from tuber_studio.persona.assets.memes import MemeCatalog, MemeLabels, MemeSource


def _make_png(color=(30, 120, 210), *, marker: int = 0) -> bytes:
    img = Image.new("RGB", (128, 128), color)
    draw = ImageDraw.Draw(img)
    draw.rectangle([16 + marker * 4, 16, 96, 96], fill=(240, 230, 180))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class _FakeInspector:
    async def inspect(self, content, *, mime=None):
        with Image.open(io.BytesIO(content)) as img:
            return {
                "mime_type": "image/png",
                "extension": "png",
                "width": img.width,
                "height": img.height,
                "frames": 1,
                "animated": False,
            }


def test_meme_labels_and_source_kinds_and_legacy_alter_table(settings, store):
    store.db.executescript(
        """
        DROP TABLE IF EXISTS meme_labels;
        DROP TABLE IF EXISTS meme_pins;
        DROP TABLE IF EXISTS meme_assets;
        DROP TABLE IF EXISTS meme_usage_log;
        CREATE TABLE meme_assets(
            asset_id TEXT PRIMARY KEY, title TEXT NOT NULL, emotions TEXT NOT NULL,
            sha256 TEXT NOT NULL, storage_kind TEXT NOT NULL, blob_name TEXT NOT NULL,
            image_info TEXT NOT NULL, bytes INTEGER NOT NULL, source TEXT NOT NULL,
            license TEXT NOT NULL, enabled INTEGER NOT NULL, deleted INTEGER NOT NULL DEFAULT 0,
            created_at REAL NOT NULL, usage_scope TEXT NOT NULL DEFAULT 'all_channels',
            dhash TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE meme_labels(
            asset_id TEXT PRIMARY KEY REFERENCES meme_assets(asset_id),
            tags TEXT NOT NULL,
            description TEXT NOT NULL
        );
        INSERT INTO meme_assets VALUES(
            'meme_00000000000000000000000000000001', '旧图', '["idle"]',
            '00', 'library', '00.png', '{}', 10, '{"kind":"user_upload","author":"op"}',
            '{"name":"local"}', 1, 0, 1.0, 'all_channels', ''
        );
        INSERT INTO meme_labels VALUES('meme_00000000000000000000000000000001', '["摸鱼"]', '旧描述');
        """
    )

    MemeCatalog(settings, store)
    cols = {row["name"] for row in store.all("PRAGMA table_info(meme_labels)")}
    assert {"caption_text", "usage_triggers", "meme_style"} <= cols
    assert store.one("SELECT name FROM sqlite_master WHERE type='table' AND name='meme_usage_log'")

    legacy = store.one("SELECT * FROM meme_labels WHERE asset_id=?", ("meme_00000000000000000000000000000001",))
    assert legacy["caption_text"] == ""
    assert legacy["usage_triggers"] == "[]"
    assert legacy["meme_style"] == "chibi_reaction"
    assert '"tags"' in legacy["manual_fields"] and '"description"' in legacy["manual_fields"]

    # Strict MemeLabels & MemeSource validation
    labels = MemeLabels(
        tags=["摸鱼", "摸鱼"],
        description="  描述  ",
        caption_text="  上班摸鱼中  ",
        usage_triggers=["聊到加班时", " 聊到加班时 ", "不想干活想偷懒时"],
        meme_style="text_macro",
    )
    assert labels.tags == ["摸鱼"]
    assert labels.caption_text == "上班摸鱼中"
    assert labels.usage_triggers == ["聊到加班时", "不想干活想偷懒时"]
    assert labels.meme_style == "text_macro"

    with pytest.raises(ValueError):
        MemeLabels(usage_triggers=["bad\x00trigger"])
    with pytest.raises(ValueError):
        MemeLabels(caption_text="bad\x00caption")
    with pytest.raises(ValueError):
        MemeLabels(meme_style="invalid_style")  # type: ignore[arg-type]

    src_local = MemeSource(kind="local_pack", author="pack_author")
    src_ext = MemeSource(kind="external_channel_ingest", author="qq_user")
    assert src_local.kind == "local_pack" and src_ext.kind == "external_channel_ingest"


async def test_fts5_gallery_search_model_fields_and_fallback(settings, store, monkeypatch):
    catalog = MemeCatalog(settings, store)
    catalog.inspector = _FakeInspector()
    fts = GalleryFtsIndex(store)
    if not fts.fts5_available:
        pytest.skip("SQLite FTS5 unavailable in environment")

    a1 = await catalog.register(
        "whale",
        _make_png((20, 90, 200), marker=1),
        title="摊平摆烂",
        emotions=["idle"],
        source={"kind": "local_pack", "author": "artist1"},
        license={"name": "CC0"},
        tags=["摸鱼", "日常"],
        description="小鲸鱼趴在地上",
        caption_text="今天不想干活",
        usage_triggers=["被催更想偷懒时", "聊到周一不想上班时", "想摆烂摸鱼时"],
        meme_style="text_macro",
    )
    a2 = await catalog.register(
        "whale",
        _make_png((220, 80, 40), marker=2),
        title="开心干饭",
        emotions=["cheerful"],
        source={"kind": "local_pack", "author": "artist2"},
        license={"name": "CC0"},
        tags=["干饭", "美食"],
        description="端着饭碗准备开吃",
        caption_text="开饭啦",
        usage_triggers=["聊到午饭晚饭吃什么时", "庆祝完成任务去吃大餐时"],
        meme_style="chibi_reaction",
    )

    fields = model_fields(a1)
    assert fields["caption_text"] == "今天不想干活"
    assert fields["usage_triggers"] == ["被催更想偷懒时", "聊到周一不想上班时", "想摆烂摸鱼时"]
    assert fields["meme_style"] == "text_macro"
    assert a1["caption_text"] in catalog.selection_prompt("whale")

    # FTS5 + situational trigger shortlist picks a1 for work avoidance and a2 for meal talk
    items = catalog.list("whale")
    picks_slacking = shortlist(items, "周一好累不想干活，想偷懒摸鱼", {"text": "催更了"}, store=store)
    assert picks_slacking[0]["asset_id"] == a1["asset_id"]

    picks_eating = shortlist(items, "今晚去吃顿好的开饭", {"text": "晚饭吃啥"}, store=store)
    assert picks_eating[0]["asset_id"] == a2["asset_id"]

    # update_labels syncs FTS index dynamically
    updated = catalog.update_labels(
        a2["asset_id"],
        caption_text="深夜夜宵启动",
        usage_triggers=["半夜饿了聊夜宵时", "推荐烧烤火锅时"],
        meme_style="scene_art",
    )
    assert updated["caption_text"] == "深夜夜宵启动"
    assert updated["meme_style"] == "scene_art"
    bm25_hits = GalleryFtsIndex(store).query_bm25("深夜夜宵")
    assert a2["asset_id"] in bm25_hits

    # Graceful non-FTS5 lexical fallback when FTS5 unavailable
    monkeypatch.setattr(
        "tuber_studio.persona.assets.gallery_search.detect_fts5_capabilities",
        lambda db: {"fts5": False, "unicode61": False, "trigram": False},
    )
    fallback_picks = shortlist(catalog.list("whale"), "半夜聊夜宵启动", {"text": "饿了"}, store=store)
    assert fallback_picks[0]["asset_id"] == a2["asset_id"]

    # Delete removes from FTS5 index
    catalog.enable(a2["asset_id"], False)
    catalog.delete(a2["asset_id"])
    assert a2["asset_id"] not in GalleryFtsIndex(store).query_bm25("深夜夜宵")


async def test_usage_log_session_hard_exclude_and_24h_channel_decay(settings, store):
    catalog = MemeCatalog(settings, store)
    catalog.inspector = _FakeInspector()

    a1 = await catalog.register(
        "whale",
        _make_png((10, 100, 200), marker=1),
        title="摸鱼一号",
        emotions=["idle"],
        source={"kind": "user_upload", "author": "op"},
        license={"name": "local"},
        usage_triggers=["聊到摸鱼休息时"],
    )
    a2 = await catalog.register(
        "whale",
        _make_png((20, 160, 120), marker=2),
        title="摸鱼二号",
        emotions=["idle"],
        source={"kind": "user_upload", "author": "op"},
        license={"name": "local"},
        usage_triggers=["聊到摸鱼休息时"],
    )
    a3 = await catalog.register(
        "whale",
        _make_png((200, 120, 30), marker=3),
        title="摸鱼三号",
        emotions=["idle"],
        source={"kind": "user_upload", "author": "op"},
        license={"name": "local"},
        usage_triggers=["聊到摸鱼休息时"],
    )

    now = time.time()
    # Same session_key used a1 in the last 2 turns -> hard excluded from shortlist(cooldown_turns=2)
    catalog.record_usage(
        a1["asset_id"], account_id="100", character_id="whale", channel="bilibili_dm", session_key="dm:user_1", used_at=now - 20
    )
    catalog.record_usage(
        a2["asset_id"], account_id="100", character_id="whale", channel="bilibili_dm", session_key="dm:user_1", used_at=now - 10
    )
    recent = catalog.recent_usage(session_key="dm:user_1", limit=5)
    assert [r["asset_id"] for r in recent] == [a2["asset_id"], a1["asset_id"]]

    picks = shortlist(
        catalog.list("whale"),
        "今天摸鱼休息",
        {"text": "摸鱼"},
        store=store,
        channel="bilibili_dm",
        session_key="dm:user_1",
        cooldown_turns=2,
        now=now,
    )
    assert [p["asset_id"] for p in picks] == [a3["asset_id"]]

    # In a different session_key on the SAME channel within 24h: a1 & a2 are NOT hard-excluded,
    # but their score decays so unused a3 ranks first!
    picks_other_session = shortlist(
        catalog.list("whale"),
        "今天摸鱼休息",
        {"text": "摸鱼"},
        store=store,
        channel="bilibili_dm",
        session_key="dm:user_2",
        cooldown_turns=2,
        now=now,
    )
    assert picks_other_session[0]["asset_id"] == a3["asset_id"]
    assert {p["asset_id"] for p in picks_other_session} == {a1["asset_id"], a2["asset_id"], a3["asset_id"]}

    # Uses older than 24h on the channel do NOT decay score (unlike <24h uses on the same channel)
    catalog.record_usage(
        a1["asset_id"], account_id="100", character_id="whale", channel="bilibili_comment", session_key="old:a1", used_at=now - 60
    )
    catalog.record_usage(
        a2["asset_id"], account_id="100", character_id="whale", channel="bilibili_comment", session_key="old:a2", used_at=now - 60
    )
    catalog.record_usage(
        a3["asset_id"], account_id="100", character_id="whale", channel="bilibili_comment", session_key="old:1", used_at=now - 25 * 3600
    )
    picks_expired = shortlist(
        catalog.list("whale"),
        "今天摸鱼休息",
        {"text": "摸鱼"},
        store=store,
        channel="bilibili_comment",
        session_key="comment:new",
        cooldown_turns=2,
        now=now,
    )
    assert picks_expired[0]["asset_id"] == a3["asset_id"]


async def test_visual_variants_share_confirmed_receipt_cooldown(settings, store):
    catalog = MemeCatalog(settings, store)
    catalog.inspector = _FakeInspector()
    base = dict(title="打招呼", emotions=["cheerful"], source={"kind": "user_upload", "author": "owner"},
                license={"name": "local"}, interaction_labels={"interaction_direction": "主动挥手打招呼"})
    original = await catalog.register("whale", _make_png(marker=1), dhash="0000000000000000", **base)
    similar = await catalog.register("whale", _make_png(marker=2), dhash="000000000000001f", **base)
    different = await catalog.register("whale", _make_png(marker=3), dhash="ffffffffffffffff", **base)
    assert model_fields(original)["interaction_direction"] == "主动挥手打招呼"
    if GalleryFtsIndex(store).fts5_available:
        assert original["asset_id"] in GalleryFtsIndex(store).query_bm25("主动挥手打招呼")
    receipt = dict(account_id="a", character_id="whale", channel="test", session_key="t", receipt_key="confirmed-1")
    first = catalog.record_usage(original["asset_id"], **receipt)
    assert catalog.record_usage(original["asset_id"], **receipt)["id"] == first["id"]
    assert len(catalog.recent_usage(session_key="t")) == 1
    catalog.enable(original["asset_id"], False)
    with pytest.raises(ValueError, match="送达回执"):
        catalog.delete(original["asset_id"])
    assert catalog.read(original["asset_id"], "whale", allow_disabled=True)["content"] == _make_png(marker=1)
    candidates = shortlist(catalog.list("whale"), "打招呼", "早安", store=store,
                          channel="test", session_key="t", account_id="a", character_id="whale")
    assert [item["asset_id"] for item in candidates] == [different["asset_id"]]
    other = shortlist(catalog.list("whale"), "打招呼", "早安", store=store,
                      channel="test", session_key="t", account_id="b", character_id="whale")
    assert similar["asset_id"] in {item["asset_id"] for item in other}


async def test_bundled_media_action_variants_manual_labels_and_nullable_selection(settings, store):
    from tuber_studio.persona.assets.harvester.vlm_screener import _sample_frames_bounded
    from tuber_studio.persona.assets.meme_dhash import dhash_matches

    catalog = MemeCatalog(settings, store)
    items = await catalog.seed_existing()
    nap = next(a for a in items if a["title"] == "先睡一会儿")
    sleeping = next(a for a in items if a["source"]["url"].endswith("/dense-sleep.png") and a["animated"])
    flower = next(a for a in items if a["source"]["url"].endswith("/issue-32-062.webp"))
    assert "CC0" in flower["license"]["name"]
    assert nap["source"]["author"] == sleeping["source"]["author"] == "YunYueSama"
    nap_bytes = catalog.read(nap["asset_id"], "whale")["content"]
    gif_bytes = catalog.read(sleeping["asset_id"], "whale")["content"]
    assert len(_sample_frames_bounded(nap_bytes)) == 1
    frames = _sample_frames_bounded(gif_bytes)
    assert len(frames) == 3 and frames[0]["time_ms"] == 0 and frames[0]["time_ms"] < frames[1]["time_ms"] < frames[2]["time_ms"]
    assert not dhash_matches(nap["dhash"], sleeping["dhash"])  # distinct media, same gesture

    for item in (nap, sleeping):
        catalog.label(item["asset_id"], {"action_group": "小睡", "standalone_response": "yes",
                                         "usage_triggers": ["想睡觉", "困了休息"], "avoid_context": "严肃求助"})
    catalog.label(flower["asset_id"], {"action_group": "送花", "usage_triggers": ["恭喜送花"], "standalone_response": "yes"})
    catalog.update_labels(nap["asset_id"], {"action_group": "其他", "standalone_response": "no"}, manual=False, retagged=True)
    nap, sleeping, flower = (catalog.read(a["asset_id"], "whale")["asset"] for a in (nap, sleeping, flower))
    assert nap["action_group"] == "小睡" and nap["standalone_response"] == "yes"
    assert "action_group" in nap["manual_fields"] and "standalone_response" in nap["manual_fields"]
    known = [nap, sleeping, flower]
    ranked = shortlist(known, "困了休息", "", store=store)
    assert ranked[0]["asset_id"] in {nap["asset_id"], sleeping["asset_id"]}
    assert sum(asset["action_group"] == "小睡" for asset in ranked) == 1
    # Negative-context annotations are available to the model, not positive search features.
    assert not GalleryFtsIndex(store).query_bm25("严肃求助")
    assert catalog.select({"asset_id": None}, "whale", offered_ids={a["asset_id"] for a in known}) is None

    receipt = dict(account_id="a", character_id="whale", channel="test", session_key="t", receipt_key="confirmed-real-motion")
    first = catalog.record_usage(sleeping["asset_id"], **receipt)
    assert catalog.record_usage(sleeping["asset_id"], **receipt)["id"] == first["id"]
    after = shortlist(known, "困了休息", "", store=store, channel="test", session_key="t",
                      account_id="a", character_id="whale")
    # All relevant action variants are cooled down; an unrelated flower must
    # not become a replacement merely because it is the remaining image.
    assert after == []
    other = shortlist(known, "困了休息", "", store=store, channel="test", session_key="t",
                      account_id="b", character_id="whale")
    assert any(asset["action_group"] == "小睡" for asset in other)

    # Eight locally bundled CC0 reactions: human-reviewed visual annotations.
    # These are real artwork bytes and the actual catalog/ranker, not a VLM accuracy claim.
    cases = (
        ("025", ["被戳鼻子", "熟人捏脸", "别戳我脸"], "被碰脸时不满", "别戳我脸啦！"),
        ("064", ["赖床", "窝在被窝", "不想起床"], "窝在被子", "早上赖床 不想起床"),
        ("040", ["馋甜点", "想吃蛋糕", "来一块蛋糕"], "想着蛋糕", "馋了来一块蛋糕"),
        ("065", ["累趴了", "瘫倒", "摆烂"], "趴平", "加班结束，累趴了摆烂"),
        ("062", ["送花", "表达喜欢", "送束花"], "送花", "谢谢你，给你送束花"),
        ("060", ["代码报错", "电脑出问题", "对电脑生气"], "对电脑恼火", "代码报错，电脑又炸了"),
        ("035", ["喊话", "拿喇叭", "通知大家"], "喊话", "各位看过来，我有话喊"),
        ("071", ["想事情", "陷入思考", "让我想想"], "思考", "让我想想怎么回事"),
    )
    curated = []
    for suffix, triggers, group, incoming in cases:
        item = next(a for a in items if a["source"]["url"].endswith(f"/issue-32-{suffix}.webp"))
        assert "CC0" in item["license"]["name"]
        item = catalog.label(item["asset_id"], {"usage_triggers": triggers, "action_group": group,
                                                "standalone_response": "yes", "avoid_context": "正式报告"})
        curated.append(item)
    top = recall3 = 0
    mismatches = []
    for case, expected in zip(cases, curated):
        picks = shortlist(curated, "", case[-1], store=store)
        winner = picks[0]["asset_id"] if picks else None
        hit = winner == expected["asset_id"]
        top += hit
        recall3 += expected["asset_id"] in {item["asset_id"] for item in picks[:3]}
        if not hit:
            mismatches.append((case[0], picks[0]["title"] if picks else "null"))
    assert top >= 7 and recall3 >= 7, f"reviewed sticker context recall: {top}/8, {recall3}/8"
    print(f"bundled CC0 visual/context top-1: {top}/8; top-3: {recall3}/8; top-1 misses: {mismatches}")

def test_short_action_cue_handles_reordered_words_without_matching_distant_characters():
    from tuber_studio.persona.assets.gallery_search import _short_action_signal

    assert _short_action_signal("挥手", "把手挥起来") > 0
    assert _short_action_signal("撑伞", "把伞撑开") > 0
    assert _short_action_signal("挥手", "手里拿着电脑从早上忙到下午终于把衣袖挥开") == 0
    assert _short_action_signal("挥手", "挥手告别") == 0  # exact phrase already scored

async def test_reviewed_different_real_actions_do_not_share_dhash_cooldown(settings, store):
    from tuber_studio.persona.assets.meme_dhash import dhash_matches
    catalog = MemeCatalog(settings, store)
    items = await catalog.seed_existing()
    snack = next(item for item in items if item["title"] == "吃一口")
    sulk = next(item for item in items if item["title"] == "哼，抱手")
    startled = next(item for item in items if item["title"] == "咦？")
    assert dhash_matches(snack["dhash"], sulk["dhash"])
    assert dhash_matches(sulk["dhash"], startled["dhash"])
    for a, group in ((snack, "吃点心"), (sulk, "抱臂闹别扭"), (startled, "惊讶睁眼")):
        catalog.label(a["asset_id"], {"action_group": group, "usage_triggers": [group]})
    picks = [catalog.read(a["asset_id"], "whale")["asset"] for a in (snack, sulk, startled)]
    catalog.record_usage(sulk["asset_id"], account_id="a", character_id="whale",
                         channel="test", session_key="test:a", receipt_key="real-samples-isolated")
    result = shortlist(picks, "吃点心", "吃点心", store=store, channel="test", session_key="test:a",
                       account_id="a", character_id="whale")
    assert snack["asset_id"] in {a["asset_id"] for a in result}
    assert sulk["asset_id"] not in {a["asset_id"] for a in result}


async def test_no_generic_visual_match_with_real_reviewed_archive_assets(settings, store):
    catalog = MemeCatalog(settings, store)
    root = settings.root / "assets/whale/memes"
    common = dict(emotions=["idle"], source={"kind": "local_pack", "author": "1cyberlangke1"},
                  license={"name": "CC0 1.0", "url": "https://github.com/lmy414/ai-girl-stickers/issues/32"})
    flat = await catalog.register("whale", (root / "archive-flat-whale.webp").read_bytes(), title="原地摊平摸鱼",
                                  tags=["趴平", "摸鱼"], usage_triggers=["今天想摆烂", "下班躺平"], **common)
    laptop = await catalog.register("whale", (root / "archive-laptop-rage.webp").read_bytes(),
                                    title="对电脑抓狂", tags=["报错", "抓狂"], usage_triggers=["代码报错", "电脑报错"],
                                    description="对电脑露出抓狂表情，情绪变化明显。", **common)
    allowed = [flat, laptop]
    assert shortlist(allowed, "今天画了一张合照，月光照着海面。", [], store=store) == []
    assert shortlist(allowed, "磁通量变化率对应感应电动势。", [], store=store) == []
    assert shortlist(allowed, "三天多没出来了，今晚终于出来透口气。", [], store=store) == []
    assert shortlist(allowed, "电脑报错，程序又崩了，气得我抓狂。", [], store=store)[0]["asset_id"] == laptop["asset_id"]
    assert shortlist(allowed, "今天想摆烂摸鱼", [], store=store)[0]["asset_id"] == flat["asset_id"]
