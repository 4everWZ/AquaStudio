"""Live and dynamic public contexts use the same business-date holiday observation."""
import json
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from tuber_studio.app import runtime as runtime_module
from tuber_studio.core.models import Event, Reply
from tuber_studio.live.session import state as state_module
from tuber_studio.persona.context import situation
from tuber_studio.persona.context.temporal import format_volatile_clock
from tuber_studio.persona.control_specs import PERSONA_FICTIONAL_LIFE_ENABLED_KEY


@pytest.mark.parametrize(("instant", "enabled", "title"), [
    (datetime(2026, 12, 24, 17, tzinfo=UTC), True, "圣诞节"),
    (datetime(2026, 12, 22, 10, tzinfo=UTC), True, "冬至"),
    (datetime(2026, 12, 25, 17, tzinfo=UTC), True, None),
    (datetime(2026, 12, 24, 17, tzinfo=UTC), False, None),
])
async def test_live_calendar_is_optional_local_and_independent_of_story(runtime, store, monkeypatch, instant, enabled, title):
    clock = format_volatile_clock(now=instant)
    monkeypatch.setattr(situation, "datetime", SimpleNamespace(now=lambda _: instant))
    store.set(PERSONA_FICTIONAL_LIFE_ENABLED_KEY, False)
    registry = runtime.plugins.get_registry("observation")
    registry.set_enabled("business_calendar", enabled)
    expected = registry.calendar(instant, "Asia/Taipei")
    captured = []

    async def generate(messages, character, event_id, source_text=None):
        msg = next(m for m in messages if m["content"].startswith("直播间状态快照："))
        captured.append(json.loads(msg["content"].split("：", 1)[1]))
        assert any(clock in m["content"] for m in messages)
        return Reply(spoken_text="回来啦！", reply_to=[event_id])

    monkeypatch.setattr(runtime.llm, "generate", generate)
    await runtime.control("start")
    event = Event(event_id="holiday-greeting", text="Aqua 我回来啦，今天在播什么呀？").model_dump(mode="json")
    reply, _ = await runtime.generate_reply("live:" + runtime.live.session_id, runtime.character, event)
    assert reply.spoken_text == "回来啦！"
    assert captured[0]["world_state"]["situation"]["calendar_opportunities"] == expected
    if title:
        assert any(item["title"] == title for item in expected)
    else:
        assert not expected
    await runtime.control("stop")


async def test_one_live_frame_does_not_mix_two_business_dates(runtime, store, monkeypatch):
    before = datetime(2026, 12, 25, 15, 59, 59, tzinfo=UTC)
    after = datetime(2026, 12, 25, 16, 0, 0, tzinfo=UTC)
    store.set(PERSONA_FICTIONAL_LIFE_ENABLED_KEY, False)
    snapshot = []
    async def generate(messages, character, event_id, source_text=None):
        msg = next(m for m in messages if m["content"].startswith("直播间状态快照："))
        snapshot.append(json.loads(msg["content"].split("：", 1)[1])["world_state"]["situation"])
        assert any(format_volatile_clock(now=before) in m["content"] for m in messages)
        return Reply(spoken_text="回来啦！", reply_to=[event_id])
    monkeypatch.setattr(runtime.llm, "generate", generate)
    # Model assembly begins before midnight; its subsequent read crosses into the next local day.
    monkeypatch.setattr(runtime_module, "read_situation",
                         lambda plugins, tz: situation.read_situation(plugins, tz, now=before))
    monkeypatch.setattr(state_module, "read_situation",
                         lambda plugins, tz: situation.read_situation(plugins, tz, now=after))
    await runtime.control("start")
    event = Event(event_id="midnight-greeting", text="Aqua 我回来啦，今天在播什么呀？").model_dump(mode="json")
    await runtime.generate_reply("live:" + runtime.live.session_id, runtime.character, event)
    assert snapshot[0]["date"] == "2026-12-25"
    assert snapshot[0]["calendar_opportunities"][0]["id"] == "christmas:2026"
    await runtime.control("stop")
