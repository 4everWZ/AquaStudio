"""Unit tests for L3 observation source plugins, registry fault isolation, and operations.facade helpers."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from tests.support.builders import browsing as browsing
from tuber_studio.agent.observations import (
    ObservationPluginRegistry,
    register_builtin_observation_plugins,
)
from tuber_studio.agent.observations.ai_feeds import AIFeedsPlugin
from tuber_studio.agent.observations.fictional_life_adapter import FictionalLifePlugin
from tuber_studio.agent.observations.operator_drop import OperatorDropPlugin, ingest_drop
from tuber_studio.agent.observations.registry import creator_sightings
from tuber_studio.agent.observations.system_evolution import SystemEvolutionPlugin
from tuber_studio.core.observations import ObservationContext
from tuber_studio.core.plugins import PluginHealth, PluginMeta
from tuber_studio.persona.control_specs import PERSONA_FICTIONAL_LIFE_ENABLED_KEY
from tuber_studio.persona.memory.fictional_life import FictionalLifeService, LifeProposal
from tuber_studio.persona.memory.observations import ObservationLedger, save_observation_policy

_ATOM_SAMPLE = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Example AI Releases</title>
  <entry>
    <id>tag:github.com,2026:Release/1001</id>
    <title>DeepSeek-R2 Major Model Release</title>
    <link rel="alternate" href="https://github.com/deepseek-ai/DeepSeek-V3/releases/tag/v2.0.0" />
    <updated>2026-12-10T10:00:00Z</updated>
    <summary type="html">&lt;p&gt;New reasoning and multimodal capabilities.&lt;/p&gt;</summary>
  </entry>
  <entry>
    <id>tag:github.com,2026:Release/1002</id>
    <title>chore: bump deps and fix typo</title>
    <link rel="alternate" href="https://github.com/deepseek-ai/DeepSeek-V3/releases/tag/v2.0.1-rc1" />
    <updated>2026-12-11T10:00:00Z</updated>
    <summary>minor patch</summary>
  </entry>
</feed>
"""


def _seed_operations_tables(store) -> None:
    with store.db:
        store.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS browsing_video_progress(
                account_id TEXT NOT NULL,
                character_id TEXT NOT NULL,
                bvid TEXT NOT NULL,
                material TEXT NOT NULL,
                decisions TEXT NOT NULL DEFAULT '[]',
                updated_at REAL NOT NULL,
                main_decision TEXT,
                read_state TEXT NOT NULL DEFAULT 'unread',
                watch_evidence TEXT,
                PRIMARY KEY(account_id, character_id, bvid)
            );
            CREATE TABLE IF NOT EXISTS dynamic_posts(
                id INTEGER PRIMARY KEY,
                decision_id INTEGER,
                character_id TEXT,
                character_version INTEGER,
                model TEXT,
                content TEXT,
                reason TEXT,
                source_ids TEXT,
                sources TEXT,
                status TEXT,
                receipt TEXT,
                error TEXT,
                created_at REAL,
                updated_at REAL,
                published_at REAL,
                attempted_at REAL,
                content_hash TEXT,
                manual INTEGER,
                account_id TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS browsing_comment_timeline(
                account_id TEXT,
                character_id TEXT,
                resource TEXT,
                root_id TEXT,
                comment_id TEXT,
                parent_comment_id TEXT,
                author_uid TEXT,
                author_name TEXT,
                text TEXT,
                created_at REAL,
                resource_author_uid TEXT,
                PRIMARY KEY(account_id, character_id, resource, root_id, comment_id)
            );
            CREATE TABLE IF NOT EXISTS browsing_comment_observations(
                account_id TEXT,
                character_id TEXT,
                resource TEXT,
                root_id TEXT,
                comment_id TEXT,
                via TEXT,
                round_id TEXT,
                observed_at REAL,
                PRIMARY KEY(account_id, character_id, resource, root_id, comment_id, via, round_id)
            );
            CREATE TABLE IF NOT EXISTS browsing_intents(
                id TEXT PRIMARY KEY,
                account_id TEXT,
                character_id TEXT,
                kind TEXT,
                status TEXT,
                target TEXT
            );
            """
        )


async def test_registry_registers_builtins_and_isolates_failures(store):
    ledger = ObservationLedger(store)
    registry = ObservationPluginRegistry(store=store)
    metas = register_builtin_observation_plugins(
        registry,
        ledger=ledger,
        store=store,
        fetch_fn=lambda _url: _ATOM_SAMPLE,
    )
    assert {m.id for m in metas} == {
        "system_evolution",
        "ai_feeds",
        "bilibili_sightings",
        "operator_drop",
        "fictional_life",
        "business_calendar",
        "desktop_perception",
    }
    assert registry.is_enabled("fictional_life") is False
    assert registry.is_enabled("ai_feeds") is True

    class _BrokenPlugin:
        meta = PluginMeta(id="broken_obs", domain="observation", name="故障插件", default_enabled=True)

        async def collect(self, _ctx: ObservationContext):
            raise RuntimeError("simulated plugin crash")

        def health(self) -> PluginHealth:
            return PluginHealth(plugin_id=self.meta.id, domain="observation", enabled=True, status="ready")

    registry.register(_BrokenPlugin())
    res = await registry.collect_all(
        ObservationContext(character_id="whale", account_id="1001", now_ts=1700000100.0),
        ledger=ledger,
    )
    assert "broken_obs" in res["errors"]
    health_map = {h.plugin_id: h for h in registry.list_health()}
    assert health_map["broken_obs"].status == "degraded"
    assert health_map["ai_feeds"].status == "ready"
    assert any(item.kind == "official_release" for item in res["items"])


async def test_system_evolution_baseline_and_sanitized_translation(store, tmp_path):
    ledger = ObservationLedger(store)
    milestones_file = tmp_path / "milestones.json"
    milestones_file.write_text(
        json.dumps(
            [
                {
                    "id": "m_live_duet",
                    "date": "2026-12-14",
                    "scope": "public",
                    "title": "解锁了直播互动新能力",
                    "plain_fact": "现在直播的时候也能更自然地跟着弹幕接歌和互动了。",
                    "self_relevance": 0.85,
                    "tags": ["live"],
                }
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    snapshot_state = {
        "model_display_name": "Omni-4",
        "enabled_plugins": ["ai_feeds"],
        "outfit_names": ["深蓝女仆装"],
        "visual_self_anchor_enabled": False,
        "mounted_adapters": ["studio"],
        "milestones": [],
    }
    plugin = SystemEvolutionPlugin(
        ledger=ledger,
        store=store,
        runtime_snapshot_provider=lambda: dict(snapshot_state),
        milestones_path=milestones_file,
    )
    ctx = ObservationContext(character_id="whale", account_id="1001", now_ts=1700001000.0)

    # First collection saves baseline silently without spamming
    first = await plugin.collect(ctx)
    assert first == []
    assert ledger.get_evolution_snapshot("whale:1001") is not None

    # Second collection detects real deltas and translates to natural OC facts
    snapshot_state.update(
        {
            "model_display_name": "Omni-4.5",
            "enabled_plugins": ["ai_feeds", "bilibili_sightings"],
            "outfit_names": ["深蓝女仆装", "冬日海军大衣"],
            "visual_self_anchor_enabled": True,
            "mounted_adapters": ["studio", "bilibili"],
            "milestones": ["m_live_duet"],
        }
    )
    second = await plugin.collect(
        ObservationContext(character_id="whale", account_id="1001", now_ts=1700002000.0)
    )
    assert len(second) == 6
    for item in second:
        assert item.kind == "system_evolution"
        assert item.scope == "public"
        assert item.fictional is False
        text = f"{item.title} {item.plain_fact}"
        assert "tuber_studio" not in text
        assert ".py" not in text
        assert not re.search(r"\b[0-9a-f]{7,40}\b", text, re.I)
        assert not re.search(r"\b[a-z]+_[a-z0-9_]+\b", text)
        assert "100.64.0.42" not in text


async def test_ai_feeds_parses_atom_filters_noise_and_respects_cooldown(store, tmp_path):
    ledger = ObservationLedger(store)
    save_observation_policy(store, {"ai_feeds_poll_hours": 6})
    feeds_cfg = tmp_path / "feeds.json"
    feeds_cfg.write_text(
        json.dumps(
            {
                "version": 1,
                "major_keywords": ["release", "major", "model", "multimodal"],
                "exclude_patterns": [
                    r"\bpatch\b",
                    r"\btypo\b",
                    r"\brc\d*\b",
                    r"\bbump\b",
                    r"\bdeps\b",
                    r"\bchore\b",
                ],
                "feeds": [
                    {
                        "id": "deepseek_releases",
                        "vendor": "DeepSeek",
                        "url": "https://github.com/deepseek-ai/DeepSeek-V3/releases.atom",
                        "base_relevance": 0.72,
                        "tags": ["ai", "deepseek"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    calls: list[str] = []

    def fake_fetch(url: str) -> str:
        calls.append(url)
        return _ATOM_SAMPLE

    plugin = AIFeedsPlugin(ledger=ledger, store=store, feeds_path=feeds_cfg, fetch_fn=fake_fetch)
    t0 = 1700000000.0
    items = await plugin.collect(ObservationContext(character_id="whale", account_id="1001", now_ts=t0))
    assert len(calls) == 1
    assert len(items) == 1
    assert items[0].kind == "official_release"
    assert items[0].scope == "public"
    assert items[0].fictional is False
    assert items[0].surface_policy == "silent_store"
    assert "DeepSeek-R2 Major Model Release" in items[0].plain_fact

    # Within 6-hour cooldown: does not fetch again
    too_soon = await plugin.collect(
        ObservationContext(character_id="whale", account_id="1001", now_ts=t0 + 3600.0)
    )
    assert too_soon == []
    assert len(calls) == 1

    # Past 6-hour cooldown: polls again
    after_cooldown = await plugin.collect(
        ObservationContext(character_id="whale", account_id="1001", now_ts=t0 + 6 * 3600.0 + 10.0)
    )
    assert len(calls) == 2
    assert len(after_cooldown) == 1


async def test_bilibili_sightings_watched_and_receipt_backed_own_post_followup(store):
    _seed_operations_tables(store)
    with store.db:
        store.db.execute(
            "INSERT INTO browsing_video_progress VALUES(?,?,?,?,?,?,?,?,?)",
            (
                "1001",
                "whale",
                "BV1xx411c7mD",
                json.dumps(
                    {
                        "metadata": {
                            "title": "深海鲸歌纪录片",
                            "owner": "自然小馆",
                            "owner_uid": "888001",
                            "description": "介绍座头鲸迁徙声呐的科普片段。",
                            "tags": ["科普", "海洋"],
                        }
                    },
                    ensure_ascii=False,
                ),
                '["like"]',
                1700000500.0,
                "like",
                "complete",
                None,
            ),
        )
        # Published dynamic with verified receipt dynamic_id
        store.db.execute(
            "INSERT INTO dynamic_posts(id, character_id, content, status, receipt, published_at, account_id) "
            "VALUES(?,?,?,?,?,?,?)",
            (
                10,
                "whale",
                "今天试穿了新的深蓝小外套！",
                "published",
                json.dumps({"dynamic_id": "9988776655"}),
                1700000400.0,
                "1001",
            ),
        )
        # Unverified draft dynamic (must NOT produce followups)
        store.db.execute(
            "INSERT INTO dynamic_posts(id, character_id, content, status, receipt, published_at, account_id) "
            "VALUES(?,?,?,?,?,?,?)",
            (11, "whale", "未发布的草稿", "pending_review", None, None, "1001"),
        )
        # Viewer comment (unreplied)
        store.db.execute(
            "INSERT INTO browsing_comment_timeline VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                "1001",
                "whale",
                "dynamic:9988776655",
                "55001",
                "55001",
                None,
                "77001",
                "海风观众",
                "小鲸鱼这件外套太可爱啦！",
                1700000600.0,
                "1001",
            ),
        )
        # Viewer comment already replied via browsing_intents
        store.db.execute(
            "INSERT INTO browsing_comment_timeline VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                "1001",
                "whale",
                "dynamic:9988776655",
                "55002",
                "55002",
                None,
                "77002",
                "老粉",
                "昨晚直播辛苦啦",
                1700000550.0,
                "1001",
            ),
        )
        store.db.execute(
            "INSERT INTO browsing_intents VALUES(?,?,?,?,?,?)",
            ("intent_1", "1001", "whale", "reply_public", "published", json.dumps({"parent": "55002"})),
        )
        # Own account comment (must be excluded)
        store.db.execute(
            "INSERT INTO browsing_comment_timeline VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                "1001",
                "whale",
                "dynamic:9988776655",
                "55003",
                "55003",
                None,
                "1001",
                "大肥鱼",
                "谢谢大家来看！",
                1700000580.0,
                "1001",
            ),
        )
        store.db.execute(
            "INSERT INTO browsing_comment_observations VALUES(?,?,?,?,?,?,?,?)",
            ("1001", "whale", "dynamic:9988776655", "55001", "55001", "own_dynamic", "r1", 1700000650.0),
        )

    plugin = creator_sightings(store=store, browsing_provider=SimpleNamespace(store=store))
    items = await plugin.collect(
        ObservationContext(character_id="whale", account_id="1001", now_ts=1700000700.0)
    )

    watched = [item for item in items if item.kind == "watched_video_highlight"]
    followups = [item for item in items if item.kind == "own_post_followup"]
    assert len(watched) == 1
    assert watched[0].surface_policy == "digest_only"
    assert watched[0].fictional is False
    assert watched[0].evidence["bvid"] == "BV1xx411c7mD"

    assert len(followups) == 1
    fu = followups[0]
    assert fu.fictional is False
    assert fu.evidence["dynamic_id"] == "9988776655"
    assert fu.evidence["comment_id"] == "55001"
    assert fu.evidence["author_name"] == "海风观众"
    assert fu.evidence["source_url"] == "https://t.bilibili.com/9988776655#reply55001"
    assert fu.evidence["preferred_visual_hint"] == "chibi_reaction"
    assert "小鲸鱼这件外套太可爱啦！" in fu.plain_fact
    assert "海风观众" in fu.plain_fact


async def test_operator_drop_validates_https_and_collects_incrementally(store):
    ledger = ObservationLedger(store)
    plugin = OperatorDropPlugin(ledger=ledger, store=store)

    with pytest.raises(ValueError):
        ingest_drop(ledger, title="不安全链接", plain_fact="测试", url="http://example.com/a")
    with pytest.raises(ValueError):
        ingest_drop(ledger, title="私网链接", plain_fact="测试", url="https://100.64.0.42/secret")
    with pytest.raises(ValueError):
        ingest_drop(ledger, title="本地域名", plain_fact="测试", url="https://studio.local/path")

    res = ingest_drop(
        ledger,
        title="深海声学新文章",
        plain_fact="号主丢来一篇讲鲸歌频率变化的小短文。",
        url="https://example.org/whale-acoustics",
        scope="owner",
        character_id="whale",
        account_id="1001",
        tags=("科普",),
        now_ts=1700000100.0,
    )
    assert res["inserted"] is True
    assert res["item"]["kind"] == "operator_drop"
    assert res["item"]["fictional"] is False
    assert res["item"]["scope"] == "owner"

    collected = await plugin.collect(
        ObservationContext(character_id="whale", account_id="1001", now_ts=1700000200.0)
    )
    assert len(collected) == 1
    assert collected[0].evidence["url"] == "https://example.org/whale-acoustics"

    # Incremental cursor suppresses already-collected drop
    again = await plugin.collect(
        ObservationContext(character_id="whale", account_id="1001", now_ts=1700000300.0)
    )
    assert again == []


async def test_operator_drop_batches_by_ingestion_order_after_restart(store, settings):
    from tests.support.stores import STARTUP_MIGRATIONS
    from tuber_studio.core.store import Store

    ledger = ObservationLedger(store)
    plugin = OperatorDropPlugin(ledger=ledger, store=store)
    ctx = ObservationContext(character_id="whale", account_id="1001", now_ts=1700001000.0)

    def put(index, ts, *, account="1001"):
        return ingest_drop(ledger, title=f"Note {index}", plain_fact=f"Fact {index}",
                           character_id="whale", account_id=account, now_ts=ts)["item"]["id"]

    ids = [put(index, 1700000000.0 + index) for index in range(51)]
    hidden = put(56, 1700000051.0, account="other")
    archived = put(57, 1700000052.0)
    assert ledger.archive(archived)
    assert [item.id for item in await plugin.collect(ctx)] == ids[:50]
    # Source clock does not determine admission order; identical and older timestamp inputs are distinct.
    same = put(51, 1700000049.0)
    older = put(52, 1700000001.0)
    store.db.execute("VACUUM")
    reopened = Store(settings.runtime / "test.sqlite3", [], migrations=STARTUP_MIGRATIONS)
    try:
        other_ledger = ObservationLedger(reopened)
        resumed = OperatorDropPlugin(ledger=other_ledger, store=reopened)
        assert [item.id for item in await resumed.collect(ctx)] == [ids[50], same, older]
        assert await resumed.collect(ctx) == []
        assert hidden not in {row["id"] for row in other_ledger.query_owner(character_id="whale", account_id="1001")}
        assert put(52, 1700002000.0) == older  # existing semantic dedup does not enqueue another item
        assert await resumed.collect(ctx) == []
        latest = put(53, 1700000050.0)
        assert [item.id for item in await resumed.collect(ctx)] == [latest]
    finally:
        reopened.close()


async def test_operator_drop_legacy_cursor_preserves_old_cutoff_without_replay(store):
    ledger = ObservationLedger(store)
    # Represent the actual old SQLite schema, not just an old cursor in the new schema.
    store.execute("DROP TRIGGER operator_drop_ingress_insert")
    store.execute("DROP TABLE operator_drop_ingress")
    ctx = ObservationContext(character_id="whale", account_id="1001", now_ts=1700001000.0)

    def put(index, ts):
        return ingest_drop(ledger, title=f"Note {index}", plain_fact=f"Fact {index}",
                           character_id="whale", account_id="1001", now_ts=ts)["item"]["id"]

    put(0, 1700000010.0)
    usable = [put(index, 1700000020.0 + index) for index in range(1, 52)]
    put(60, 1700000010.0)  # legacy timestamp semantics excluded this record, not the earlier eligible sequence
    ledger.set_cursor("operator_drop", "whale:1001", {"last_observed_at": 1700000010.0}, updated_at=1700000100.0)
    ledger = ObservationLedger(store)
    plugin = OperatorDropPlugin(ledger=ledger, store=store)
    assert [item.id for item in await plugin.collect(ctx)] == usable[:50]
    new_same = put(61, 1700000010.0)
    assert [item.id for item in await plugin.collect(ctx)] == [usable[50], new_same]
    assert await plugin.collect(ctx) == []


async def test_operator_drop_first_since_window_is_preserved(store):
    ledger = ObservationLedger(store)
    plugin = OperatorDropPlugin(ledger=ledger, store=store)
    ctx = ObservationContext(character_id="whale", account_id="1001", since_ts=1700000020.0, now_ts=1700001000.0)

    def put(index, ts):
        return ingest_drop(ledger, title=f"Note {index}", plain_fact=f"Fact {index}",
                           character_id="whale", account_id="1001", now_ts=ts)["item"]["id"]

    put(0, 1700000019.0)
    boundary = put(1, 1700000020.0)
    assert [item.id for item in await plugin.collect(ctx)] == [boundary]
    later_ingress = put(2, 1700000019.0)
    assert [item.id for item in await plugin.collect(ctx)] == [later_ingress]
    assert await plugin.collect(ctx) == []


async def test_fictional_life_adapter_default_off_and_strict_fictional_isolation(store):
    service = FictionalLifeService(store)
    ledger = ObservationLedger(store)
    plugin = FictionalLifePlugin(ledger=ledger, store=store, service=service)
    assert plugin.meta.default_enabled is False

    async def fake_generator(_material):
        return LifeProposal(event="下午在海边阳台晾了一排贝壳风铃。", next_intent="晚上煮一壶热可可。")

    await service.advance(
        account_id="1001",
        character=store.character("whale"),
        now=datetime(2026, 12, 15, 15, 0, tzinfo=UTC),
        timezone="Asia/Taipei",
        generator=fake_generator,
        still_authorized=lambda: True,
        public_allowed=True,
    )

    ctx = ObservationContext(character_id="whale", account_id="1001", now_ts=1700000500.0)
    # Disabled by default via fictional_life_enabled(store) == False
    assert await plugin.collect(ctx) == []

    # Enable fictional_life_enabled in store
    store.set(PERSONA_FICTIONAL_LIFE_ENABLED_KEY, True)
    items = await plugin.collect(ctx)
    assert len(items) == 1
    item = items[0]
    assert item.kind == "fictional_story"
    assert item.fictional is True
    assert item.surface_policy == "digest_only"

    ledger.record(item)
    assert ledger.query_public(character_id="whale", account_id="1001", include_fictional=False) == []
    assert len(ledger.query_public(character_id="whale", account_id="1001", include_fictional=True)) == 1

async def test_account_feedback_does_not_invent_creation_origin_or_cross_account_receipt(store):
    _seed_operations_tables(store)
    account, char = "1001", "whale"
    with store.db:
        for resource, cid, resource_owner in (
            ("BV1xx411c7mD", "55010", account),
            ("dynamic:9988776601", "55011", "2002"),
            ("dynamic:9988776602", "55012", account),
            ("dynamic:9988776603", "55013", account),
        ):
            store.db.execute(
                "INSERT INTO browsing_comment_timeline VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (account, char, resource, cid, cid, None, "77001", "观众", "配色好看", 1700000600., resource_owner),
            )
            store.db.execute(
                "INSERT INTO browsing_comment_observations VALUES(?,?,?,?,?,?,?,?)",
                (account, char, resource, cid, cid, "own_comment", "r1", 1700000650.),
            )
        for post_id, dynamic_id, owner in ((51, "9988776601", ""), (52, "9988776602", account)):
            store.db.execute(
                "INSERT INTO dynamic_posts(id,character_id,content,status,receipt,published_at,account_id) VALUES(?,?,?,?,?,?,?)",
                (post_id, char, "公开发布", "published", json.dumps({"dynamic_id": dynamic_id}), 1700000400., owner),
            )
    plugin = creator_sightings(store=store, browsing_provider=SimpleNamespace(store=store))
    items = await plugin.collect(ObservationContext(character_id=char, account_id=account, now_ts=1700000700.))
    feedback = {i.evidence["comment_id"]: i for i in items if i.kind == "own_post_followup"}
    assert set(feedback) == {"55010", "55012", "55013"}
    assert "我的视频" not in feedback["55010"].plain_fact
    assert "账号" in feedback["55010"].plain_fact
    assert feedback["55010"].evidence["publication_origin"] == "account_publication"
    assert feedback["55012"].evidence["publication_origin"] == "workshop_recorded"
    assert feedback["55013"].evidence["publication_origin"] == "account_publication"

    from tuber_studio.operations.channels.dynamics.life_sources import life_seed
    from tuber_studio.operations.channels.dynamics.observation_sources import public_observation_sources

    ledger = ObservationLedger(store)
    legacy = feedback["55010"].model_copy(update={"plain_fact": "观众在我的原创视频下留言配色好看。",
        "evidence": {k: v for k, v in feedback["55010"].evidence.items()
                     if k not in {"publication_origin", "account_feedback_verified"}}})
    ledger.record(legacy)
    assert store.one("SELECT plain_fact FROM observation_items WHERE id=?", (legacy.id,))["plain_fact"] == legacy.plain_fact
    readback = ObservationLedger.lookup(store, legacy.id)
    assert readback["evidence"]["account_feedback_verified"] and "我的原创视频" not in readback["plain_fact"]
    (actual,) = public_observation_sources(store, character_id=char, account_id=account)
    assert life_seed(actual) and actual["publication_origin"] == "account_publication"
    assert public_observation_sources(store, character_id=char, account_id="2002") == []
    store.execute("UPDATE browsing_comment_timeline SET resource_author_uid=? WHERE comment_id=?", ("2002", "55010"))
    (stale,) = public_observation_sources(store, character_id=char, account_id=account)
    assert not life_seed(stale)
    assert stale["publication_origin"] == "unknown" and "原创" not in stale["text"]
    assert ObservationLedger.lookup(store, legacy.id)["surface_policy"] == "digest_only"
    assert store.one("SELECT plain_fact FROM observation_items WHERE id=?", (legacy.id,))["plain_fact"] == legacy.plain_fact


async def test_account_feedback_native_inbox_event_and_conflicting_timeline(browsing):
    from tuber_studio.operations.channels.dynamics.life_sources import life_seed
    from tuber_studio.operations.channels.dynamics.observation_sources import public_observation_sources
    from tuber_studio.operations.inbox.own_comments import enqueue_own_comments

    runtime = browsing.runtime
    await runtime.heartbeat.close()
    store, account, char = runtime.store, "1001", runtime.character["id"]
    bvid, cid = "BV1xx411c7mD", "55010"
    enqueue_own_comments(runtime.browsing, account, 1700000000,
                         {"resource_type": "video", "oid": "12345", "bvid": bvid},
                         [{"created_at": 1700000600, "platform_user_id": "77001", "comment_id": cid,
                           "display_name": "观众", "thread_id": cid, "content": "这个颜色很好看。"}], character_id=char)
    assert store.one("SELECT COUNT(*) n FROM browsing_events WHERE account_id=? AND kind='own_comment'", (account,))["n"] == 1
    plugin = creator_sightings(store=store, browsing_provider=runtime.browsing)
    items = await plugin.collect(ObservationContext(character_id=char, account_id=account, now_ts=1700000700.))
    (item,) = [i for i in items if i.kind == "own_post_followup"]
    assert item.evidence["publication_origin"] == "account_publication"
    assert not [i for i in await plugin.collect(ObservationContext(character_id="other", account_id=account, now_ts=1700000700.))
                if i.kind == "own_post_followup"]
    ledger = ObservationLedger(store)
    ledger.record(item)
    (source,) = public_observation_sources(store, character_id=char, account_id=account)
    assert life_seed(source) and source["original_comment"]["text"] == "这个颜色很好看。"
    store.execute("INSERT INTO browsing_comment_timeline(account_id,character_id,resource,root_id,comment_id,author_uid,author_name,text,created_at,resource_author_uid) VALUES(?,?,?,?,?,?,?,?,?,?)",
                  (account, char, bvid, cid, cid, "77001", "观众", "这个颜色很好看。", 1700000600., "2002"))
    assert not [i for i in await plugin.collect(ObservationContext(character_id=char, account_id=account, now_ts=1700000800.))
                if i.kind == "own_post_followup"]
    (source,) = public_observation_sources(store, character_id=char, account_id=account)
    assert not life_seed(source)


async def test_observation_consumer_isolates_missing_and_invalid_methods_and_reloads_replacement(store):
    from types import SimpleNamespace

    registry = ObservationPluginRegistry(store=store)
    observations = []

    async def invalid(ctx):
        return {"not": "a list"}

    async def healthy(ctx):
        observations.append(ctx.config["limit"])
        return []

    for key, method in (("missing", None), ("invalid", invalid), ("ready", healthy)):
        source = SimpleNamespace(meta=PluginMeta(id=key, domain="observation", name=key))
        if method:
            source.collect = method
        registry.register(source)
        registry.set_config(key, {"limit": 5})
    ctx = ObservationContext()
    result = await registry.collect_all(ctx)
    assert set(result["errors"]) == {"missing", "invalid"}
    assert observations == [5]
    assert {h.plugin_id for h in registry.list_health() if h.status == "degraded"} == {"missing", "invalid"}
    registry.register(SimpleNamespace(meta=registry.get_meta("missing"), collect=healthy), replace=True)
    await registry.collect_plugin("missing", ctx)
    assert observations == [5, 5]
    assert registry.list_health()[0].status == "ready"
    registry.set_enabled("missing", False)
    await registry.collect_plugin("missing", ctx)
    assert observations == [5, 5]
