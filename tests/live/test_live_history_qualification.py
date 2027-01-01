"""Replay captured history offline; a separate fixture tests verified-account routing."""
import asyncio
import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from tests.support.live_overlay import _Overlay, _wait_for
from tuber_studio.core.live_plugins import gift_coin_value
from tuber_studio.core.models import Event, Reply
from tuber_studio.live.plugins.gift_catalog import extract_gift_fields
from tuber_studio.operations.channels.dynamics.turns import dynamic_activity_summary
from tuber_studio.persona.control_specs import (
    PERSONA_ALWAYS_ON_ACTIVITY_ENABLED_KEY,
    PERSONA_FICTIONAL_LIFE_ENABLED_KEY,
)


@pytest.fixture
def historical():
    path = os.getenv("AQUA_LIVE_REPLAY_HISTORY")
    if not path:
        pytest.skip("Set AQUA_LIVE_REPLAY_HISTORY to the redacted offline history export")
    records = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    assert len(records) == 19
    return records


def test_historical_receipts_do_not_invent_bilibili_account(runtime, store, historical):
    char = runtime.character
    sessions = {record["session"] for record in historical}
    assert len(sessions) == 6
    for sid in sessions:
        store.execute("INSERT INTO sessions VALUES(?,?,?,?,?)", (sid, char["id"], char["version"], time.time(), ""))
    for n, record in enumerate(historical):
        ev = Event.model_validate(record["event"])
        assert not ev.metadata.get("_live_account")
        db_id, fresh = store.add_event(ev, record["session"], record["event_status"])
        assert fresh
        # Copy authoritative historic receipt state, not a new playback.
        store.execute(
            "INSERT INTO jobs(id,event_id,session_id,character_id,character_version,status,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (f"historical-job-{n}", db_id, record["session"], char["id"], char["version"],
             record["job_status"], time.time(), time.time()),
        )
        check = {"fictional_life": record["fictional_life"]} if record["fictional_life"] else {}
        store.update_job(f"historical-job-{n}", text=record["spoken"], emotion=record["emotion"],
                         animation_id=record["animation"], answer_check=check)
    neutral = runtime.activity_state.snapshot(char["id"], account_id="", limit=20)
    assert len(neutral["recent_live_sessions"]) == 6
    assert sum(row["completed_turns"] for row in neutral["recent_live_sessions"]) == 16
    assert not runtime.activity_state.snapshot(char["id"], account_id="900", limit=20)["recent_live_sessions"]
    runtime.episodic_fts.rebuild_from_store()
    entries = store.all("SELECT source_key,account_id FROM memory_episodic_entries WHERE source_kind='live_spoken_episode'")
    assert len(entries) == 16 and all(not e["account_id"] for e in entries)


async def test_live_gift_and_barrage_share_verified_role_and_receipt_state(runtime, store, monkeypatch, historical):
    char = runtime.character
    store.set(PERSONA_ALWAYS_ON_ACTIVITY_ENABLED_KEY, True)
    story = runtime.fictional_life
    async def generate_story(_):
        return {"event": "隔离回放中的纸鲸尾巴修好了。"}
    await story.advance(now=datetime.now(UTC), account_id="900", character=char, timezone="Asia/Taipei",
                        still_authorized=lambda: True, generator=generate_story)
    store.set(PERSONA_FICTIONAL_LIFE_ENABLED_KEY, True)

    # Same content as a real recorded mock gift / Bilibili-marked barrage.
    # The account proof and room below are synthetic, not the historical platform identity.
    flower_rows = [row for row in historical if row["event"]["type"] == "gift"
                   and row["event"]["metadata"].get("gift_name") == "小花花"]
    assert len(flower_rows) == 2
    assert [extract_gift_fields(row["event"])[1] for row in flower_rows] == [100, 100]
    gift = next(row for row in flower_rows if row["job_status"] == "completed")
    chat = next(row for row in historical if row["event"]["platform"] == "bilibili")
    overlay = _Overlay()
    captured = []
    async def generate(messages, character, event_id, source_text=None):
        frame = json.dumps(messages, ensure_ascii=False)
        assert "纸鲸尾巴修好了" in frame
        row = gift if event_id == "verified-gift" else chat
        captured.append((event_id, frame))
        return Reply(spoken_text=row["spoken"], reply_to=[event_id],
                     emotion=row["emotion"], animation_id=row["animation"])
    monkeypatch.setattr(runtime.llm, "generate", generate)
    await runtime.control("start")  # isolated fixture, no external platform transport
    owner = await runtime.live.attach_overlay(overlay)

    async def finish(result, ack):
        seen = {ack["playback_token"]}
        assert await runtime.live.acknowledge(owner, ack | {"type": "ended"})
        async with asyncio.timeout(5):
            while store.job(result["job_id"])["status"] != "completed":
                next_play = next((m for m in overlay.messages if m["type"] == "play" and m["job_id"] == result["job_id"] and m["playback_token"] not in seen), None)
                if next_play:
                    token = next_play["playback_token"]
                    seen.add(token)
                    next_ack = {"job_id": result["job_id"], "playback_token": token}
                    assert await runtime.live.acknowledge(owner, next_ack | {"type": "started"})
                    assert await runtime.live.acknowledge(owner, next_ack | {"type": "ended"})
                await asyncio.sleep(.01)
        await _wait_for(lambda: not runtime.live.busy)

    async def play(row, identity, *, end):
        event = Event.model_validate(row["event"]).model_copy(update={
            "platform": "bilibili", "room_id": "qualification-room", "event_id": identity,
            "platform_user_id": "123" if identity == "verified-gift" else "124",
        })
        result = await runtime.live.submit(event, verified_account_id="900")
        assert result["status"] == "queued", result
        play = await _wait_for(lambda: next((m for m in overlay.messages if m["type"] == "play"
                                                   and m["job_id"] == result["job_id"]), None))
        assert play["emotion"] == row["emotion"] and play["animation_id"] == row["animation"]
        ack = {"job_id": play["job_id"], "playback_token": play["playback_token"]}
        assert await runtime.live.acknowledge(owner, ack | {"type": "started"})
        if end:
            await finish(result, ack)
        return result, ack, event

    gift_result, gift_ack, gift_event = await play(gift, "verified-gift", end=False)
    before = runtime.activity_state.snapshot(char["id"], account_id="900")
    assert next(s for s in before["recent_live_sessions"] if s["session_id"] == runtime.live.session_id)["completed_turns"] == 0
    await finish(gift_result, gift_ack)
    # Duplicate gift cannot repeat either effects or speech.
    assert (await runtime.live.submit(gift_event, verified_account_id="900"))["status"] == "duplicate"
    assert runtime.live.presence.gift_leaderboard(room=("bilibili", "qualification-room"))["total_coins"] == 100

    chat_result, chat_ack, _ = await play(chat, "verified-chat", end=True)
    assert [event_id for event_id, _ in captured] == ["verified-gift", "verified-chat"]
    assert "小花花" in captured[0][1] and "gift_context" in captured[0][1]
    assert "最近直播" in captured[1][1] and "已播 1 轮" in captured[1][1]
    shared = runtime.activity_state.snapshot(char["id"], account_id="900")
    assert next(s for s in shared["recent_live_sessions"] if s["session_id"] == runtime.live.session_id)["completed_turns"] == 2
    assert not runtime.activity_state.snapshot(char["id"], account_id="901")["recent_live_sessions"]
    owner_activity = runtime.world_state.owner_context(char, "900").activity
    public_activity = dynamic_activity_summary(SimpleNamespace(runtime=runtime, store=store),
                                               char["id"], "900", "Asia/Taipei")
    assert "已播 2 轮" in owner_activity and "已播 2 轮" in public_activity
    assert store.job(gift_result["job_id"])["status"] == store.job(chat_result["job_id"])["status"] == "completed"

    # No native follow event contract. Do not synthesize one or conflate it with a chat/gift.
    with pytest.raises(ValidationError):
        Event(type="follow")
    original_session = runtime.live.session_id
    await runtime.control("stop")
    await runtime.control("start")
    assert runtime.live.session_id != original_session
    assert (await runtime.live.submit(gift_event, verified_account_id="900"))["status"] == "duplicate"
    assert runtime.live.presence.gift_leaderboard(room=("bilibili", "qualification-room"))["total_coins"] == 0
    assert next(s for s in runtime.activity_state.snapshot(char["id"], account_id="900")["recent_live_sessions"]
                if s["session_id"] == original_session)["completed_turns"] == 2
    runtime.episodic_fts.rebuild_from_store()
    assert len(store.all("SELECT * FROM memory_episodic_entries WHERE source_kind='live_spoken_episode' AND account_id='900'")) == 2
    await runtime.control("stop")


@pytest.mark.parametrize(("meta", "expected"), [
    ({"coins": 100}, 100),
    ({"price": 10, "coin": 20, "total_coin": 30, "coins": 40}, 10),
    ({"coin": 20, "total_coin": 30, "coins": 40}, 20),
    ({"total_coin": 30, "coins": 40}, 30),
    ({}, 0),
])
def test_gift_amount_alias_and_legacy_priority(meta, expected):
    assert gift_coin_value(meta) == expected
    assert extract_gift_fields({"metadata": meta})[1] == expected
