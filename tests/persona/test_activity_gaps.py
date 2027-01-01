"""The owner prompt sees only actual, independent time gaps from its granted history."""

import time

import httpx
import pytest

from tests.support.fake_comment_assignment import Channel, bind_studio
from tuber_studio.agent.tasks.history import history_preference
from tuber_studio.agent.voice.private_call import call_world
from tuber_studio.app import create_app
from tuber_studio.core.store import dump
from tuber_studio.persona.memory.daily import MemoryChanged


async def test_world_gaps_distinguish_runtime_activity_and_current_owner_history(settings, monkeypatch):
    channel = Channel()
    app = create_app(settings, adapter=channel)
    state, runtime = app.state, app.state.runtime
    bind_studio(state, channel, monkeypatch)
    char, account = runtime.character, channel.account
    now = time.time()
    principal = runtime.tasks.identity.principal
    world = runtime.world_state

    def round_record(identity, when, *, preview=0, status="completed", viewed=1, role_version=None):
        runtime.store.execute(
            "INSERT INTO browsing_rounds(id,account_id,character_id,character_version,status,preview,config,metrics,"
            "created_at,updated_at,source_pipeline) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (identity, account, char["id"], role_version or char["version"], status, preview, "{}",
             dump({"viewed": viewed}), when - 10, when, "discovery"),
        )

    def owner_turn(identity, when, *, owner=principal, account_id=account, conversation=None, assistant_only=False):
        runtime.store.execute(
            "INSERT INTO operator_chat_turns VALUES(?,?,?,?,?,?)",
            (identity, char["id"], char["version"], "私聊原文", dump({"account_id": account_id, "owner_source": owner,
                "private": True, "conversation_id": conversation or char["id"], "assistant_only": assistant_only}), when),
        )

    def write_record(identity, when, *, automatic=1, status="published"):
        runtime.store.execute(
            "INSERT INTO account_writes(token,account_id,character_id,character_version,intent,channel,recipient,"
            "automatic,epoch,status,started_at,receipt) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (identity, account, char["id"], char["version"], identity, "comments", "200", automatic, 0, status, when,
             dump({"rpid": "500"}) if status == "published" else None),
        )

    try:
        assert not any(phrase in world.owner_context(char, account).context for phrase in ("停止运行", "上次记录到", "上次收到搭档"))
        runtime.store.set("system_runtime_heartbeat_at", now - 2 * 86400 - 100)
        runtime.daily_memory.check_and_record_downtime(char["id"], char["version"], now - 50)
        round_record("actual", now - 4 * 86400)
        round_record("preview", now - 200, preview=1)
        round_record("idle", now - 100, viewed=0)
        round_record("unstarted", now - 60, status="queued")
        round_record("other-version", now - 30, role_version=999)
        write_record("unknown", now - 20, status="uncertain")
        write_record("manual", now - 15, automatic=0)
        owner_turn("actual", now - 6 * 86400)
        owner_turn("other-owner", now - 60, owner="someone-else")
        owner_turn("other-account", now - 55, account_id="other")
        owner_turn("other-conversation", now - 45, conversation="other")
        owner_turn("outbound", now - 20, assistant_only=True)
        context = world.owner_context(char, account)
        assert "上次工作台运行记录约 2 天" in context.text_context()
        assert "自主浏览或运营送达为4天" in context.text_context()
        assert "收到搭档发言为6天" in context.text_context()
        assert "私聊原文" not in context.text_context()
        voice, *_ = call_world(runtime, char, account)
        assert voice.text_context() == context.text_context()
        assert not world.owner_context(char, account, temporary=True).text_context()
        assert "收到搭档发言" not in world.owner_context(char, account, focused=True).text_context()
        assert "收到搭档发言" not in str(world.social_context(char, account, "qq", "other", channel="direct_message"))
        runtime.validate_memory_delivery(context.audit)
        mixed = world.owner_context(char, account, contact_request_id="returning-turn")
        assert not world.owner_contact_history_available(mixed.audit, char, account, "returning-turn", now - 1)
        # A later ordinary startup no longer projects the earlier recovery event.
        runtime.store.set("system_runtime_started_at", now)
        bound = world.owner_context(char, account, contact_request_id="returning-turn")
        owner_turn("returning-turn", now - 1)
        runtime.validate_memory_delivery(bound.audit)
        assert world.owner_contact_history_available(bound.audit, char, account, "returning-turn", now - 1)
        assert not world.owner_contact_history_available(bound.audit, char, "other", "returning-turn", now - 1)
        assert not world.owner_contact_history_available(
            bound.audit | {"organized_memory": [{"id": "other"}]}, char, account, "returning-turn", now - 1,
        )
        # Another independently recorded inbound contact still invalidates the in-flight gap.
        owner_turn("other-valid-contact", now - .5)
        with pytest.raises(MemoryChanged, match="联系记录"):
            runtime.validate_memory_delivery(bound.audit)
        # Past delivery stays historical even when another authorized contact has arrived.
        assert world.owner_contact_history_available(bound.audit, char, account, "returning-turn", now - 1)
        runtime.store.execute("INSERT INTO memory_source_tombstones VALUES(?,?,?)", (principal, char["id"], "turn:actual"))
        assert not world.owner_contact_history_available(bound.audit, char, account, "returning-turn", now - 1)
        runtime.store.execute("DELETE FROM memory_source_tombstones WHERE owner=? AND character=? AND source_key=?",
                              (principal, char["id"], "turn:actual"))
        # Restore the fixture for the permission and conversation regression below.
        runtime.store.execute("DELETE FROM operator_chat_turns WHERE request_id IN ('returning-turn','other-valid-contact')")

        history_preference(runtime, False)
        assert not world.owner_contact_history_available(bound.audit, char, account, "returning-turn", now - 1)
        with pytest.raises(MemoryChanged):
            runtime.validate_memory_delivery(context.audit)
        assert "收到搭档发言" not in world.owner_context(char, account).text_context()
        history_preference(runtime, True)
        assert "收到搭档发言为6天" in world.owner_context(char, account).text_context()
        await state.operator_chat.clear()
        assert "收到搭档发言" not in world.owner_context(char, account).text_context()
        assert "自主浏览或运营送达为4天" in world.owner_context(char, account).text_context()
        write_record("recent", now - 22 * 3600)
        assert "上次记录到自主浏览" not in world.owner_context(char, account).text_context()
    finally:
        await runtime.close()
        await channel.close()
        runtime.store.close()


async def test_activity_state_clock_uses_the_same_current_owner_contact_as_world(settings, monkeypatch):
    channel = Channel()
    app = create_app(settings, adapter=channel)
    state, runtime = app.state, app.state.runtime
    bind_studio(state, channel, monkeypatch)
    char, account = runtime.character, channel.account
    principal, now = runtime.tasks.identity.principal, time.time()
    real_at = now - 5 * 86400

    def record(identity, when, *, version=None, message="私聊原文", **result):
        payload = {"account_id": account, "owner_source": principal, "private": True,
                   "conversation_id": char["id"]} | result
        runtime.store.execute("INSERT INTO operator_chat_turns VALUES(?,?,?,?,?,?)", (
            identity, char["id"], version or char["version"], message, dump(payload), when,
        ))

    record("actual-owner", real_at)
    record("previous-role", now - 70, version=char["version"] + 99)
    record("previous-owner", now - 60, owner_source="former-owner")
    record("previous-conversation", now - 50, conversation_id="other")
    record("assistant-only", now - 40, assistant_only=True)
    record("not-private", now - 30, private=False)
    record("call-handoff", now - 20, call_origin={"call_id": "unrelated"})
    record("different-account", now - 10, account_id="other")
    headers = {"Authorization": "Bearer " + settings.admin_token}

    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://127.0.0.1") as client:
            async def clock(scope="owner"):
                response = await client.get("/api/v1/persona/activity-state", headers=headers, params={
                    "character_id": char["id"], "account_id": account, "scope": scope,
                })
                return response.raise_for_status().json()

            snapshot = await clock()
            assert snapshot["operation_clock"]["last_owner_interaction_at"] == real_at
            context = runtime.world_state.owner_context(char, account)
            assert context.audit["owner_gaps"]["contact"]["at"] == real_at
            assert "最近收到号主私聊" not in context.activity  # no unaudited duplicate in model input
            assert "收到搭档发言为5天" in context.text_context()
            assert "私聊原文" not in snapshot["summary"]
            assert "last_owner_interaction_at" not in (await clock("public"))["operation_clock"]

            memory = runtime.daily_memory
            memory.private_owner = "replacement-owner"
            assert (await clock())["operation_clock"]["last_owner_interaction_at"] is None
            assert "收到搭档发言" not in runtime.world_state.owner_context(char, account).text_context()
            memory.private_owner = principal
            assert (await clock())["operation_clock"]["last_owner_interaction_at"] == real_at
            history_preference(runtime, False)
            assert (await clock())["operation_clock"]["last_owner_interaction_at"] is None
            assert "收到搭档发言" not in runtime.world_state.owner_context(char, account).text_context()
            history_preference(runtime, True)
            memory.set_preference((account, char["id"], char["version"]), False)
            assert (await clock())["operation_clock"]["last_owner_interaction_at"] is None
            memory.set_preference((account, char["id"], char["version"]), True)
            assert (await clock())["operation_clock"]["last_owner_interaction_at"] == real_at
            runtime.episodic_fts.delete_by_source("owner_chat_turn", "actual-owner", tombstone=True)
            assert (await clock())["operation_clock"]["last_owner_interaction_at"] is None
            with pytest.raises(MemoryChanged):
                runtime.validate_memory_delivery(context.audit)

            # A real new role version must not inherit contact times of older versions.
            new_role = runtime.store.save_character(char)
            assert new_role["version"] != char["version"]
            assert (await clock())["operation_clock"]["last_owner_interaction_at"] is None
            new_at = now - 86400
            record("new-current-contact", new_at, version=new_role["version"])
            assert (await clock())["operation_clock"]["last_owner_interaction_at"] == new_at
    finally:
        await runtime.close()
        await channel.close()
        runtime.store.close()
