"""Actual authenticated Workbench reply, dynamic-only projection and consent isolation."""

import json
import time
from datetime import datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from tests.support.agent_helpers import CHAT, turn
from tests.support.agent_helpers import studio as studio
from tests.support.operations_helpers import service as service
from tests.support.social_channels import Wire, direct, receive, set_access
from tuber_studio.agent.chat import router as turn_router
from tuber_studio.agent.chat.models import ChatIntent
from tuber_studio.agent.social.models import Decision
from tuber_studio.agent.tasks.history import history_preference
from tuber_studio.operations.channels.dynamics import drafter
from tuber_studio.persona.memory.activity_gaps import latest_autonomous_activity
from tuber_studio.persona.memory.life_facts import (
    life_consent,
    public_life_day_key,
    public_life_facts,
    record_considered_life_sources,
    record_life_day_considered,
)


async def test_workbench_late_chat_uses_completed_replies_and_separate_consent(studio, monkeypatch):
    runtime, client = studio
    await runtime.heartbeat.close()
    account = "100"
    runtime.browsing.discovery.remember_account(account)
    char = runtime.character
    dynamics = runtime.browsing.dynamics
    policy = "/api/v1/operations/dynamics/policy"
    assert dynamics._source_account() == account
    zone = ZoneInfo("Asia/Taipei")
    start = (datetime.now(zone) + timedelta(days=1)).replace(hour=23, minute=15, second=0, microsecond=0).timestamp()
    now = [start - 3600]
    monkeypatch.setattr(time, "time", lambda: now[0])
    async def set_consent(patch):
        shown = (await client.get(policy)).raise_for_status().json()
        return (await client.put(policy, json=patch | {
            "consent_scope_token": shown["consent_scope_token"],
        })).raise_for_status().json()

    enabled = await set_consent({"share_late_chat_fact": True})
    assert enabled["base"]["share_late_chat_fact"] and not enabled["base"]["share_workbench_late_chat_fact"]

    async def route(ctx, ch, acc, req, data, *_args, **_kwargs):
        if data.message == "FAIL":
            raise ValueError("isolated failed execution")
        now[0] += 60
        result = ChatIntent(action="chat")
        result._identity_reply = True
        result._reply_markdown = "PRIVATE_REPLY"
        return result

    monkeypatch.setattr(turn_router, "route_chat_turn", route)

    async def exchange(stamp, msg, **fields):
        now[0] = stamp
        response = await turn(client, msg, **fields)
        assert "workbench_life_reply" not in response
        return response

    def facts(bound_ids=()):
        return public_life_facts(runtime, char, account, now[0], timezone="Asia/Taipei", bound_ids=bound_ids)

    # A pre-opt-in real pair cannot inherit the social consent.
    await exchange(start - 360, "PRIVATE_PRIOR")
    await exchange(start + 900, "PRIVATE_PRIOR_2")
    now[0] = start + 6 * 3600
    assert facts() == []
    # Only new workbench consent; old social consent is unchanged.
    now[0] = start + 1000
    enabled = await set_consent({"share_workbench_late_chat_fact": True})
    assert enabled["base"]["share_late_chat_fact"] and enabled["base"]["share_workbench_late_chat_fact"]
    a = await exchange(start + 1100, "PRIVATE_SENTINEL_1")
    now[0] = start + 1400
    bad = await client.post(CHAT, json={"request_id": str(uuid4()), "message": "FAIL"})
    assert bad.status_code >= 400
    await exchange(start + 1900, "PRIVATE_TEMP", temporary=True, window=[])
    now[0] = start + 6 * 3600
    assert facts() == [], "failed/temporary turns cannot supply a second valid exchange"
    b = await exchange(start + 2400, "PRIVATE_SENTINEL_2", stream=True)
    row = runtime.store.one("SELECT result,created_at FROM operator_chat_turns WHERE request_id=?", (a["request_id"],))
    marker = json.loads(row["result"])["workbench_life_reply"]
    assert marker["completed_at"] == start + 1160 and row["created_at"] == start + 1100
    row = runtime.store.one("SELECT result,created_at FROM operator_chat_turns WHERE request_id=?", (b["request_id"],))
    assert json.loads(row["result"])["workbench_life_reply"]["completed_at"] == start + 2460
    # No same-day fact. Actual local next day and purposes use the same projection.
    now[0] = start + 2500
    assert facts() == []
    now[0] = start + 6 * 3600
    (source,) = facts()
    sid = source["id"]
    assert source["type"] == "public_life_event"
    assert "PRIVATE" not in json.dumps(source, ensure_ascii=False)
    assert any(item["id"] == sid for item in dynamics._sources(bound_ids=[sid], purpose="dynamic"))
    assert all(item["id"] != sid for item in dynamics._sources(bound_ids=[sid], purpose="general"))
    assert latest_autonomous_activity(runtime.store, char, account, now[0], public_only=True) is None
    with runtime.store.db:
        record_life_day_considered(runtime.store.db, char, account, source["observed_at"], 1)
    assert facts() == [] and facts([sid]) == [source]
    assert not public_life_facts(runtime, char, "other", now[0], timezone="Asia/Taipei")
    runtime.browsing.discovery.remember_account("200")
    assert not dynamics.base_policy()["share_workbench_late_chat_fact"] and facts([sid]) == []
    runtime.browsing.discovery.remember_account(account)
    assert facts([sid]) == [source]
    # Revocation removes a bound source even after editorial consideration.
    revoked = await set_consent({"share_workbench_late_chat_fact": False})
    assert revoked["base"]["share_late_chat_fact"] and not revoked["base"]["share_workbench_late_chat_fact"]
    assert facts([sid]) == []
    # A later independently authorized evening still works, but history
    # withdrawal cannot be bypassed by turning history back on.
    new_start = start + 86400
    now[0] = new_start - 1800
    await set_consent({"share_workbench_late_chat_fact": True})
    await exchange(new_start, "PRIVATE_SENTINEL_3")
    await exchange(new_start + 1500, "PRIVATE_SENTINEL_4")
    now[0] = new_start + 6 * 3600
    (new_source,) = facts()
    assert new_source["id"] != sid
    history_preference(runtime, enabled=False)
    assert facts([new_source["id"]]) == []
    history_preference(runtime, enabled=True)
    assert facts([new_source["id"]]) == []


async def test_closeout_consumes_one_night_across_consents(studio, monkeypatch):
    runtime, client = studio
    await runtime.heartbeat.close()
    account = "100"
    runtime.browsing.discovery.remember_account(account)
    char = runtime.character
    dynamics = runtime.browsing.dynamics
    social = runtime.social
    wire = Wire()
    social.registry.register(wire)
    await social.login("wire", {})
    set_access(social, mode="auto")
    thread, _ = receive(social, direct())
    social.ingest(social.connected("wire"), [direct("verify", social.challenge(thread).code)])
    assert social.scope()[0] == account
    auth = social.owner_authorization(char)
    assert any(grant.permissions.chat and grant.thread_id == thread for grant in auth.channels)
    runtime.operations.configure({"enabled": True}, account_id=account, character=char)
    zone = ZoneInfo("Asia/Taipei")
    start = (datetime.now(zone) + timedelta(days=1)).replace(hour=23, minute=15, second=0, microsecond=0).timestamp()
    now = [start - 900]
    monkeypatch.setattr(time, "time", lambda: now[0])
    await dynamics.set_policy({"share_late_chat_fact": True, "share_workbench_late_chat_fact": True})

    async def route(ctx, ch, acc, req, data, *args, **kwargs):
        now[0] += 60
        result = ChatIntent(action="chat")
        result._identity_reply = True
        result._reply_markdown = "isolated owner answer"
        return result

    monkeypatch.setattr(turn_router, "route_chat_turn", route)
    replies = iter(["isolated channel answer one", "different isolated channel answer two"])

    async def decide(_):
        return Decision(action="reply", text=next(replies))

    monkeypatch.setattr(social, "decide", decide)
    for i, stamp in enumerate((start, start + 1500), 1):
        now[0] = stamp
        _, mid = receive(social, direct("late" + str(i), "isolated channel input " + str(i)))
        await social.process(mid)
        now[0] = stamp + 20
        await turn(client, "isolated workbench input " + str(i))
    assert len(wire.calls) == 2
    now[0] = start + 6 * 3600

    def facts(bound_ids=()):
        return public_life_facts(runtime, char, account, now[0], timezone="Asia/Taipei", bound_ids=bound_ids)

    (source,) = facts()
    assert runtime.store.one(
        "SELECT COUNT(*) n FROM operator_chat_turns WHERE json_extract(result,'$.workbench_life_reply.completed_at') IS NOT NULL"
    )["n"] == 2
    revision = life_consent(
        runtime.store, char, account, field="share_workbench_late_chat_fact", owner=runtime.daily_memory.private_owner
    )["revision"]
    sid = source["id"]

    async def authored(*args, **kwargs):
        return ({
            "action": "post", "reason": "reflection", "content": "昨晚聊得有点晚，今天想早点休息。",
            "source_ids": [sid], "link_source_ids": [], "points": [{"text": "晚聊感想", "source_ids": [sid]}],
            "next_evaluation_seconds": 1800, "editorial_decision": {
                "decision": "draft", "reason": "my own evening", "angle": "reflection",
                "source_ids": [sid], "opening_approach": "direct_detail", "life_first": True,
            },
        }, None)

    # Replace only the LLM's editorial choice. Actual source selection, snapshot,
    # storage, and considered receipt execute through the real closeout workflow.
    monkeypatch.setattr(drafter, "should_use_native_dynamic_turns", lambda _: False)
    monkeypatch.setattr(drafter, "evaluate_structured_dynamic", authored)
    run = {"id": "probe-own-evening", "account_id": account, "character_id": char["id"],
           "character_version": char["version"], "period_timezone": "Asia/Taipei",
           "period_start_at": now[0] - 3600, "period_end_at": now[0]}
    post = await dynamics.prepare_schedule_closeout(run, {"editorial_items": []}, char, guard=lambda: None)
    assert post and post["status"] == "pending_review" and post["sources"][0]["type"] == "operations_closeout"
    assert any(event["id"] == sid for event in post["sources"][0]["events"])
    assert runtime.store.get("considered:" + sid)
    day_key = public_life_day_key(char, account, source["observed_at"])
    assert runtime.store.get(day_key) and facts() == []
    await dynamics.set_policy({"share_late_chat_fact": False})
    await dynamics.set_policy({"share_late_chat_fact": True})
    assert life_consent(runtime.store, char, account, field="share_workbench_late_chat_fact",
                        owner=runtime.daily_memory.private_owner)["revision"] == revision
    assert facts() == [] and facts([sid]) == [], "a different grant must not revive the same night or the revoked source"

    for i, stamp in enumerate((start + 86400, start + 87900), 1):
        now[0] = stamp
        await turn(client, "next evening " + str(i))
    now[0] = start + 86400 + 6 * 3600
    (next_source,) = facts()
    assert next_source["observed_at"] > source["observed_at"] and next_source["id"] != sid
    assert len(wire.calls) == 2  # no real external or test publication


def test_considered_life_receipt_uses_only_explicit_verified_pool(service):
    char = service._character()
    store = service.store
    account = "isolation"
    consumed = {"id": "public-life:considered", "type": "public_life_event", "observed_at": 1760000000.0}
    unseen = {"id": "public-life:unselected", "type": "public_life_event", "observed_at": 1760086400.0}
    false_type = {"id": "public-life:not-a-life-fact", "type": "public_observation", "observed_at": 1760172800.0}
    snapshot = {"id": "operations-closeout:test", "type": "operations_closeout",
                "events": [unseen], "context_events": [consumed, false_type]}
    considered = [consumed["id"], false_type["id"], "public-life:absent-unverified"]
    with store.db:
        record_considered_life_sources(store.db, char, account, [snapshot], considered, 42)
    assert store.get(public_life_day_key(char, account, consumed["observed_at"])) == 42
    assert store.get("considered:" + consumed["id"]) == 42
    assert not store.get(public_life_day_key(char, account, unseen["observed_at"]))
    assert not store.get("considered:" + unseen["id"])
    assert not store.get("considered:" + false_type["id"])
    assert not store.get("considered:public-life:absent-unverified")

async def test_stale_late_chat_consent_form_cannot_cross_identity_or_revision(studio):
    runtime, client = studio
    await runtime.heartbeat.close()
    policy = "/api/v1/operations/dynamics/policy"
    runtime.browsing.discovery.remember_account("100")

    async def read():
        return (await client.get(policy)).raise_for_status().json()

    async def save(shown, patch):
        return await client.put(policy, json=patch | {"consent_scope_token": shown["consent_scope_token"]})

    # A current, explicit choice for each separate permission.
    a = (await save(await read(), {"share_late_chat_fact": True, "share_workbench_late_chat_fact": True})).raise_for_status().json()
    assert a["base"]["share_late_chat_fact"] and a["base"]["share_workbench_late_chat_fact"]
    fields = ("enabled", "auto_publish", "evaluate_interval_seconds", "min_post_interval_seconds",
              "quiet_window_enabled", "share_late_chat_fact", "share_workbench_late_chat_fact", "max_posts_per_day")
    old_form = {field: a["base"][field] for field in fields}
    before_interval = old_form["min_post_interval_seconds"]
    old_form["min_post_interval_seconds"] += 1
    runtime.browsing.discovery.remember_account("200")
    b = await read()
    assert a["consent_scope_token"] != b["consent_scope_token"]
    assert not b["base"]["share_late_chat_fact"] and not b["base"]["share_workbench_late_chat_fact"]
    before = b["base"]
    assert (await save(a, old_form)).status_code == 409
    # Old unbound scripts may edit ordinary settings but not carry either disclosure value.
    assert (await client.put(policy, json=old_form)).status_code == 409
    assert (await read())["base"] == before
    assert (await client.put(policy, json={"min_post_interval_seconds": before_interval + 2})).status_code == 200
    b = (await save(await read(), {"share_late_chat_fact": True, "share_workbench_late_chat_fact": True})).raise_for_status().json()
    assert b["base"]["share_late_chat_fact"] and b["base"]["share_workbench_late_chat_fact"]
    assert b["base"]["min_post_interval_seconds"] == before_interval + 2
    assert (await save(b, {"share_late_chat_fact": False})).status_code == 200
    assert (await save(b, {"share_workbench_late_chat_fact": False})).status_code == 409, "stale same-account authorization revision"
    assert (await read())["base"]["share_workbench_late_chat_fact"]
    current = await read()
    (await client.delete(CHAT)).raise_for_status()
    assert (await save(current, {"share_workbench_late_chat_fact": False})).status_code == 409
    assert (await read())["base"]["share_workbench_late_chat_fact"]
    assert (await save(await read(), {"share_workbench_late_chat_fact": False})).status_code == 200
    runtime.browsing.discovery.remember_account("100")
    assert (await read())["base"]["share_late_chat_fact"] and (await read())["base"]["share_workbench_late_chat_fact"]
    assert (await save(a, {"share_workbench_late_chat_fact": False})).status_code == 409, "switch away/back must not revive form"

    clone = runtime.character | {"id": "life-consent-test-role", "name": "test role"}
    first = runtime.store.save_character(clone)
    second = runtime.store.save_character(clone | {"name": "test second version"})
    await runtime.activate(first["id"], first["version"])
    role_a = (await save(await read(), {"share_late_chat_fact": True, "share_workbench_late_chat_fact": True})).raise_for_status().json()
    await runtime.activate(second["id"], second["version"])
    role_b = await read()
    assert not role_b["base"]["share_late_chat_fact"] and not role_b["base"]["share_workbench_late_chat_fact"]
    assert (await save(role_a, {"share_late_chat_fact": True, "share_workbench_late_chat_fact": True})).status_code == 409
    assert (await read())["base"] == role_b["base"]
