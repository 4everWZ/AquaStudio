"""Real public receipt 59/58 semantics and private-life projection, with zero platform writes."""

import json
import time
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from tests.support.operations_helpers import browsing as browsing
from tests.support.operations_helpers import service as service
from tests.support.social_channels import direct
from tests.support.social_channels import social_ready as social_ready
from tests.support.social_channels import social_studio as social_studio
from tuber_studio.agent.social.models import Decision
from tuber_studio.operations.channels.dynamics.life_sources import (
    automatic_draft_surface_allowed,
    life_seeds,
    publication_surface,
)
from tuber_studio.operations.channels.dynamics.materials import dynamic_model_material
from tuber_studio.persona.memory.activity_gaps import autonomous_return_sources, record_return_considered
from tuber_studio.persona.memory.life_facts import public_life_facts, set_life_consent


def test_actual_published_review_is_not_life_but_actual_self_correction_is():
    # De-identified production receipt 59: original solely read a third-party work.
    watched = {
        "id": "obs:watch-59",
        "type": "public_observation",
        "observation_kind": "watched_video_highlight",
        "text": "树莓派480×320屏，服务掉线就躺下；mmap /dev/fb0，脏行RGB565",
        "source_url": "https://example.test/video",
    }
    decision = {
        "action": "post",
        "source_ids": [watched["id"]],
        "content": "机器掉线的那一刻，凭什么不能被画出来？我住在 Jetson 上……",
        "editorial_decision": {
            "decision": "draft",
            "source_ids": [watched["id"]],
            "reason": "自己也想要一块屏，有当下感受",
        },
    }
    assert life_seeds([watched]) == []
    assert publication_surface(decision, [watched], [watched])["action"] == "wait"
    assert not automatic_draft_surface_allowed({"sources": [watched]})

    # Actual production receipt 58: author acknowledged two actual mistakes and corrected both original floors.
    correction = [
        {
            "id": "reply:correction-1",
            "type": "published_reply",
            "receipt_id": "1001",
            "own_life_event": {"kind": "received_correction", "prior_receipt": "11", "source_comment": "12"},
            "text": "我上一条把大模型推理误当成游戏跑分了，抱歉。",
        },
        {
            "id": "reply:correction-2",
            "type": "published_reply",
            "receipt_id": "1002",
            "own_life_event": {"kind": "received_correction", "prior_receipt": "21", "source_comment": "22"},
            "text": "我前面说3090没有NVLink说错了，官方明确支持。",
        },
    ]
    data = dict(
        decision,
        content="被评论区指出两处硬伤，我回原帖改口。",
        source_ids=[s["id"] for s in correction],
        editorial_decision={"decision": "draft", "source_ids": [s["id"] for s in correction]},
    )
    assert publication_surface(data, correction, correction)["life_publication_basis"] == "own_life"
    assert automatic_draft_surface_allowed({"sources": correction})
    assert life_seeds([watched, *correction]) == correction


def test_ordinary_delivered_reply_is_not_a_life_event_at_any_publication_gate():
    from tuber_studio.operations.channels.dynamics.life_sources import qualify_editorial_plan, topic_catalog
    ordinary = {"id": "reply:ordinary", "type": "published_reply", "receipt_id": "98",
                "text": "第三方作品的动画做得不错。"}
    for source in (ordinary, ordinary | {"type": "closeout_event", "event_kind": "public_reply"},
                   ordinary | {"type": "closeout_event", "event_kind": "public_comment"}):
        plan = {"decision": "draft", "source_ids": [source["id"]]}
        data = {"action": "post", "source_ids": [source["id"]], "editorial_decision": plan,
                "content": "刚看了别人的动画，做得不错。"}
        assert topic_catalog([source])[0]["type"] == "reference_shelf"
        assert qualify_editorial_plan(plan, [source])["decision"] == "collect"
        assert publication_surface(data, [source], [source])["action"] == "wait"
        assert not automatic_draft_surface_allowed({"sources": [source]})
        assert not automatic_draft_surface_allowed({"sources": [{"type": "operations_closeout", "events": [source]}]})
    # A saved legacy collection cannot use one unrelated life seed as a bypass.
    life = {"id": "life", "type": "autonomy_return"}
    assert not life_seeds([{"id": "organized:1", "type": "public_incident", "text": "外部评论摘录"}])
    assert life_seeds([{"id":"incident:2","type":"public_incident","text":"自己实际发生的事"}])
    assert not automatic_draft_surface_allowed({"sources": [ordinary, life]})
    assert not automatic_draft_surface_allowed({"sources": [ordinary, life],
                                                "presentation": {"life_publication_basis": "own_life"}})
    mixed = {"action":"post", "source_ids":[ordinary["id"],life["id"]],
             "editorial_decision":{"decision":"draft","source_ids":[life["id"]],
                                   "reference_ids":[ordinary["id"]]}}
    draft = publication_surface(mixed,[ordinary,life],[ordinary,life])
    assert draft["life_publication_basis"] == "own_life_with_references"
    assert automatic_draft_surface_allowed({"sources":[ordinary,life],
        "presentation":{"life_publication_basis":draft["life_publication_basis"]}})


async def test_correction_requires_bound_signal_exact_body_and_our_verified_prior(browsing):
    from tuber_studio.core.models import InteractionSignals, content_hash
    from tuber_studio.operations.kernel.closeout_material import closeout_dynamic_sources, public_period_brief
    from tuber_studio.operations.kernel.life_evidence import correction_event
    from tuber_studio.persona.interaction_ledger import DecisionLedger, _key

    store = browsing.store
    browsing.dynamics.account.display_account_id = lambda: "100"
    browsing.discovery.remember_account("100")
    DecisionLedger(store)
    account, char, version = "100", store.character()["id"], store.character()["version"]
    old, reply = "这个型号没有NVLink", "上次说错了，这个型号支持。谢谢纠正。"
    target = {"bvid": "BV1d8pU6xEZX", "root": "10", "parent": "20", "recipient": "200",
              "source_text": "有NVLink，你说错了", "interaction_id": "correct",
              "source_discussion": {
                  "source": {"comment_id": "20", "author_uid": "200", "text": "有NVLink，你说错了",
                             "parent_comment_id": "10"},
                  "parent": {"comment_id": "10", "author_uid": account, "text": old}}}
    now = time.time()
    store.execute("INSERT INTO browsing_rounds(id,account_id,character_id,character_version,status,preview,created_at,updated_at)"
                  "VALUES(?,?,?,?,?,?,?,?)", ("life-round",account,char,version,"completed",0,now-1800,now-300))
    def intent(key, body, kind, destination, rpid):
        store.execute("INSERT INTO browsing_intents(id,account_id,character_id,character_version,status,source_pipeline,"
                      "auto_authorized,receipt,text,kind,target,source_key,round_id,visibility,created_at,updated_at)"
                      "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (key,account,char,version,"published","discovery",1,json.dumps({"rpid":rpid}),
                       body,kind,json.dumps(destination),key,"life-round","public_visible",now-600,now-300))
    intent("prior",old,"top_level",{"bvid":target["bvid"]},"10")
    intent("correction",reply,"reply_public",target,"30")
    intent("ordinary","普通赞美","reply_public",target | {"interaction_id":""},"31")
    store.execute("INSERT INTO interaction_decisions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  ("correct",_key(account,char),"bilibili","pair","topic","incoming","reply","reason",0,0,1,0,0))
    store.execute("INSERT INTO interaction_proposals VALUES(?,?,?)",
                  ("correct",content_hash(reply),InteractionSignals(correction=True).model_dump_json()))
    row = {"text":reply,"character_version":version,"source_pipeline":"discovery","auto_authorized":1}
    receipt = {"rpid":"30","code":0}
    evidence = correction_event(store,account,char,row,target,receipt)
    assert evidence == {"own_life_event":{"kind":"received_correction","prior_receipt":"10","source_comment":"20"}}
    assert correction_event(store,account,char,row | {"text":"different"},target,receipt) == {}
    assert correction_event(store,account,char,row | {"source_pipeline":"manual"},target,receipt) == {}
    assert correction_event(store,account,char,row,target,{"rpid":"30","code":-1}) == {}
    wrong = target | {"source_discussion": {"source": target["source_discussion"]["source"],
                                            "parent": target["source_discussion"]["parent"] | {"author_uid":"300"}}}
    assert correction_event(store,account,char,row,wrong,receipt) == {}
    item = {"source_id":"public_reply:BV1d8pU6xEZX:30","kind":"public_reply","status":"public_visible",
            "title":"回复","excerpt":reply,"url":"https://example.test","occurred_at":1, **evidence}
    closeout, = closeout_dynamic_sources({"editorial_items":[item]})
    assert life_seeds([closeout]) == [closeout]
    regular = {x["id"]:x for x in browsing.dynamics._sources(purpose="dynamic")}
    assert life_seeds([regular["reply:browsing:correction"]])
    assert not life_seeds([regular["reply:browsing:ordinary"]])
    run = {"id":"life-run","account_id":account,"character_id":char,"character_version":version,
           "period_timezone":"Asia/Taipei","period_start_at":now-1800,"period_end_at":now}
    closeout_sources = closeout_dynamic_sources(public_period_brief(store,run))
    assert life_seeds([x for x in closeout_sources if x["id"].endswith(":30")])
    assert not life_seeds([x for x in closeout_sources if x["id"].endswith(":31")])
    store.execute("UPDATE browsing_intents SET source_pipeline='manual' WHERE id='prior'")
    assert correction_event(store,account,char,row,target,receipt) == {}


def test_independent_theme_can_actively_recall_outside_reference_without_recycling_watch():
    reading = {"id": "external", "type": "watched_video", "text": "系统状态直接显示"}
    data = {
        "action": "post",
        "content": "我想把自己的启动状态做成可以看见的界面；这一开源实践可作参考。",
        "source_ids": ["external"],
        "editorial_decision": {"decision": "draft", "source_ids": []},
        "read_sources": [reading],
    }
    accepted = publication_surface(data, [reading], [])
    assert accepted["life_publication_basis"] == "independent_reference"
    assert automatic_draft_surface_allowed(
        {"sources": [reading], "presentation": {"life_publication_basis": accepted["life_publication_basis"]}}
    )
    assert publication_surface(data, [reading], [reading])["action"] == "wait"
    assert publication_surface(dict(data, read_sources=[]), [reading], [])["action"] == "wait"


def test_real_return_carries_to_next_window_and_is_only_considered_once(service):
    char = service._character()
    store = service.store
    account = "return-test-account"
    at = datetime(2026, 12, 30, 19, 3, tzinfo=ZoneInfo("Asia/Taipei")).timestamp()
    before = at - 94.93 * 3600
    for index, stamp in enumerate((before, at, at + 300), 1):
        store.execute(
            "INSERT INTO dynamic_posts(account_id,character_id,character_version,status,manual,"
            "published_at,created_at,updated_at,receipt) VALUES(?,?,?,'published',0,?,?,?,?)",
            (
                account,
                char["id"],
                char["version"],
                stamp,
                stamp,
                stamp,
                json.dumps({"dynamic_id": str(index)}),
            ),
        )
    args = (store, char, account)
    first = autonomous_return_sources(*args, at + 301, timezone="Asia/Taipei")
    assert len(first) == 1 and "2026-12-30" in first[0]["text"]
    later = autonomous_return_sources(*args, at + 86400, timezone="Asia/Taipei")
    assert first == later
    with store.db:
        record_return_considered(store.db, first[0]["id"], 100)
    assert autonomous_return_sources(*args, at + 86401, timezone="Asia/Taipei") == []
    assert (
        autonomous_return_sources(*args, at + 86401, timezone="Asia/Taipei", bound_ids=[first[0]["id"]])
        == first
    )
    assert not autonomous_return_sources(store, char, "other-account", at + 86401, timezone="Asia/Taipei")


def test_verified_private_late_conversation_is_anonymous_retractable_and_next_day(service):
    char = service._character()
    store = service.store
    account = "life-test-account"
    zone = ZoneInfo("Asia/Taipei")
    t = datetime(2026, 12, 30, 23, 15, tzinfo=zone).timestamp()
    now = t + 6 * 3600
    set_life_consent(store, char, account, True, t - 86400)
    store.db.executescript("""
      CREATE TABLE IF NOT EXISTS social_messages(id TEXT,thread TEXT,direction TEXT,wire_id TEXT,sender TEXT,
      name TEXT,text TEXT,at REAL,forwarded INTEGER,quote TEXT,state TEXT,receipt TEXT,reply_to TEXT,grant TEXT,
      audit TEXT,voice INTEGER,source_kind TEXT);
      """)

    def pair(n, stamp, *, state="verified", sender="private-owner", voice=0, mark=True):
        # Columns needed by the real shared domain query only. The private strings
        # are explicit sentinels, never returned to the public projection.
        store.execute(
            "INSERT INTO social_messages(id,thread,direction,wire_id,sender,name,text,at,forwarded,quote,state,receipt,reply_to,grant,audit,voice,source_kind) "
            "VALUES(?,'thread-secret','in',?,?,?,'PRIVATE_TOPIC_SECRET',?,0,'','handled','','','grant-secret','',?,'user')",
            (f"in{n}", f"wire{n}", sender, "PRIVATE_NAME", stamp, voice),
        )
        store.execute(
            "INSERT INTO social_messages(id,thread,direction,wire_id,sender,name,text,at,forwarded,quote,state,receipt,reply_to,grant,audit,voice,source_kind) "
            "VALUES(?,'thread-secret','out',?,'private-account','PRIVATE_NAME','PRIVATE_REPLY_SECRET',?,0,'',?,'receipt-secret',?,'grant-secret',?,0,'self')",
            (f"out{n}", f"wireout{n}", stamp + 60, state, f"in{n}", json.dumps({"public_life_reply": mark})),
        )

    scope = SimpleNamespace(
        connected=True,
        enabled=True,
        permissions=SimpleNamespace(chat=True),
        owner_uid="private-owner",
        binding="private-binding",
        thread_id="thread-secret",
    )
    auth = SimpleNamespace(
        account_id=account, character_id=char["id"], character_version=str(char["version"]), channels=[scope]
    )

    class Social:
        def owner_authorization(self, _):
            return auth

        def conversation(self, _):
            return {}, {"granted_at": t - 86000}

        def guard_key(self, *_):
            return "grant-secret"

    runtime = SimpleNamespace(store=store, social=Social())
    # Single late message, uncertain or other participant do not establish a real evening.
    pair(1, t)
    pair(2, t + 1500, state="uncertain")
    pair(3, t + 2000, sender="stranger")
    assert public_life_facts(runtime, char, account, now, timezone="Asia/Taipei") == []
    pair(4, t + 1500)
    assert public_life_facts(runtime, char, account, t + 1600, timezone="Asia/Taipei") == []
    facts = public_life_facts(runtime, char, account, now, timezone="Asia/Taipei")
    assert len(facts) == 1 and "2026-12-30" in facts[0]["text"]
    projected = dynamic_model_material(facts[0])
    serial = json.dumps(projected, ensure_ascii=False)
    assert "observed_at" not in projected
    assert all(
        secret not in serial
        for secret in ("PRIVATE_", "thread-secret", "private-owner", "grant-secret", "private-account")
    )
    assert "source_url" not in projected and "original_author" not in projected
    set_life_consent(store, char, account, False, now)
    assert (
        public_life_facts(runtime, char, account, now, timezone="Asia/Taipei", bound_ids=[facts[0]["id"]])
        == []
    )


async def test_real_watched_receipt_only_enters_interest_shelf_not_automatic_draft(service, monkeypatch):
    watched = {
        "id": "obs:watch-59",
        "type": "public_observation",
        "observation_kind": "watched_video_highlight",
        "title": "我把家安在树莓派小屏上",
        "text": "逐字真实字幕：按脏行刷 RGB565，不靠 X 和 Wayland",
        "observed_at": time.time(),
        "source_url": "https://example.test/video",
        "fictional": False,
    }
    monkeypatch.setattr(service, "_sources", lambda **_: [watched])
    service.account.display_account_id = lambda: "injected-test-account"
    await service.set_policy({"enabled": True, "auto_publish": False})
    calls = []

    async def model(messages, schema, *, max_tokens):
        wire = json.dumps(messages, ensure_ascii=False)
        calls.append(wire)
        assert watched["id"] in wire and "仅供积累或搁置" in wire
        assert "逐字真实字幕" not in wire and "RGB565" not in wire
        return {
            "decision": "draft",
            "reason": "单条外部作品有意思，我也想要一个",
            "source_ids": [watched["id"]],
            "angle": "视频观后即时点评",
            "opening_approach": "direct_detail",
            "next_evaluation_seconds": 1800,
        }

    monkeypatch.setattr(service.runtime.operation_llm, "generate_json", model)
    decision = await service.evaluate(manual=False)
    assert decision["action"] == "collect" and decision["post_id"] is None
    assert len(calls) == 1 and not service.sent
    assert service.store.one("SELECT COUNT(*) n FROM dynamic_posts")["n"] == 0


@pytest.mark.parametrize("channel", ["wire", "qq", "telegram"])
async def test_real_social_adapter_verified_late_reply_projection_and_general_recall_denial(
    ready, monkeypatch, channel
):
    from tests.support.social_channels import Wire
    from tuber_studio.agent.social.models import SocialAccess, Update
    from tuber_studio.core.plugins import PluginMeta
    from tuber_studio.core.social import SocialProfile
    from tuber_studio.operations.facade import dynamic_sources
    from tuber_studio.persona.memory.life_facts import life_consent
    from tuber_studio.persona.memory.recall import RecallQuery, RecallSession, search_public

    state, s, wire, _ = ready
    runtime = state.runtime
    await runtime.heartbeat.close()
    if channel != "wire":
        class LocalWire(Wire):
            meta = PluginMeta(id=channel, name=channel, domain="channel", capabilities=["social"])

            def social_profile(self):
                return SocialProfile(id=channel, name=channel, platform=channel,
                                     capabilities=self.abilities, description="本地隔离", webhook=True)

        wire = LocalWire()
        s.registry.register(wire, replace=True)
        await s.login(channel, {})
    policy = s.policy()
    policy.channels[channel] = SocialAccess(capabilities=Wire.abilities, mode="auto")
    s.save_policy(Update(revision=s.revision(), policy=policy))

    def incoming(event):
        s.ingest(s.connected(channel), [event])
        thread = next(item for item in s.overview().conversations
                      if item.channel == channel and item.peer == event.peer)
        row = runtime.store.one(
            "SELECT id FROM social_messages WHERE thread=? AND direction='in' AND wire_id=?",
            (thread.id, event.id),
        )
        return thread.id, row["id"]

    key, _ = incoming(direct())
    s.ingest(s.connected(channel), [direct("verify", s.challenge(key).code)])
    char = runtime.character
    account = s.scope()[0]
    auth = s.owner_authorization(char)
    assert any(grant.permissions.chat and grant.thread_id == key for grant in auth.channels)
    runtime.operations.configure({"enabled": True}, account_id=account, character=char)
    dynamics = state.browsing.dynamics
    await dynamics.set_policy({"share_late_chat_fact": True})
    assert life_consent(runtime.store, char, account)["enabled"]
    zone = ZoneInfo("Asia/Taipei")
    tomorrow = (datetime.now(zone) + timedelta(days=1)).replace(hour=23, minute=15, second=0, microsecond=0)
    start = tomorrow.timestamp()
    replies = iter(["我也想把今天这个小故事记下来。", "这个点还在聊天，笑死鱼了。"])

    async def decide(_):
        return Decision(action="reply", text=next(replies))

    monkeypatch.setattr(s, "decide", decide)
    for idx, stamp in enumerate((start, start + 1500), 1):
        with monkeypatch.context() as clock:
            clock.setattr(time, "time", lambda: stamp)
            _, mid = incoming(direct(f"late{idx}", f"PRIVATE_SENTINEL_{idx}"))
            await s.process(mid)
    rows = runtime.store.all(
        "SELECT audit,state FROM social_messages WHERE direction='out' AND state='verified' AND thread=?",
        (key,),
    )
    assert len(rows) == 2 and all(
        row["state"] == "verified" and json.loads(row["audit"])["public_life_reply"] for row in rows
    )
    assert len(wire.calls) == 2
    with monkeypatch.context() as clock:
        clock.setattr(time, "time", lambda: start + 6 * 3600)
        (source,) = public_life_facts(runtime, char, account, time.time(), timezone="Asia/Taipei")
        sid = source["id"]
        assert "PRIVATE_SENTINEL" not in json.dumps(source, ensure_ascii=False)
        assert any(item["id"] == sid for item in dynamics._sources(bound_ids=[sid], purpose="dynamic"))
        assert all(item["id"] != sid for item in dynamic_sources(dynamics, bound_ids=[sid]))
        assert search_public(dynamics, RecallQuery(source_id=sid))["items"] == []
        row = {"character_id": char["id"], "character_version": char["version"], "sources": [source]}
        assert dynamics._valid_sources(row)
        assert not dynamics._valid_sources(row, purpose="general")
        with pytest.raises(ValueError, match="仅获准"):
            RecallSession(dynamics).restore([{"result": {"items": [source]}}])
        assert not dynamics.base_policy()["share_workbench_late_chat_fact"]
        await dynamics.set_policy({"share_late_chat_fact": False})
        assert not dynamics._valid_sources(row)
    assert len(wire.calls) == 2


async def test_closeout_outer_gate_considers_life_fact_with_no_platform_material(browsing, monkeypatch):
    from tuber_studio.infra.inference.responses_provider import FunctionCall, ResponseTurn

    browsing.bilibili_account.credentials = {"sessdata": "sess", "csrf": "csrf"}
    await browsing.configure({"discovery_enabled": False, "inbox_enabled": True, "top_level_enabled": True})
    browsing.store.set(
        "dynamic_policy", {"enabled": True, "auto_publish": False, "min_post_interval_seconds": 0}
    )
    dynamics = browsing.dynamics
    fact = {
        "id": "public-life:test-closeout",
        "type": "public_life_event",
        "fictional": False,
        "observed_at": time.time() - 60,
        "text": "昨晚真正聊得有点晚。",
    }
    monkeypatch.setattr(dynamics, "_life_event_sources", lambda *a, **kw: [fact])
    calls = []

    async def model(inputs, **options):
        wire = json.dumps(inputs, ensure_ascii=False)
        calls.append(wire)
        assert fact["text"] in wire
        return ResponseTurn(
            "wait",
            (
                FunctionCall(
                    "ed",
                    "decide_dynamic_editorial",
                    {
                        "decision": "wait",
                        "reason": "先不分享",
                        "source_ids": [],
                        "angle": "",
                        "opening_approach": "",
                        "next_evaluation_seconds": 1800,
                    },
                ),
            ),
            "",
            {},
        )

    monkeypatch.setattr(browsing.runtime, "operation_responses", SimpleNamespace(create=model), raising=False)
    start = time.time() - 1800
    schedule = await browsing.schedules.create(
        {
            "kind": "duration",
            "duration_minutes": 30,
            "scope_discovery": False,
            "closeout": {"dynamic_mode": "review", "video_mode": "off"},
        },
        now=start,
    )
    await browsing.schedules.tick(now=start + 1800)
    if worker := browsing.schedules.closeouts._worker:
        await worker
    (run,) = browsing.schedules.closeouts.list(schedule["id"])
    assert len(calls) == 1 and run["dynamic_status"] == "skipped" and not run["dynamic_id"]
    assert not browsing.store.one("SELECT 1 FROM dynamic_posts")


async def test_chat_explicit_approval_accepts_only_current_authorized_anonymous_life_fact(
    service, monkeypatch
):
    from uuid import uuid4

    from tuber_studio.agent.chat.lookup.dynamic_publication import register_dynamic_publication
    from tuber_studio.agent.tasks.runtime import TaskRuntime

    char = service._character()
    account = "100"
    service.account.display_account_id = lambda: account
    fact = {
        "id": "public-life:fact",
        "type": "public_life_event",
        "fictional": False,
        "observed_at": time.time() - 60,
        "text": "昨天晚上真正聊得很晚。",
    }
    monkeypatch.setattr(
        service, "_life_event_sources", lambda *a, **kw: [fact] if kw.get("purpose") == "dynamic" else []
    )
    data = {
        "action": "post",
        "reason": "自己的生活小事",
        "content": "昨晚聊得有点晚，今天想早点休息。",
        "source_ids": [fact["id"]],
        "next_evaluation_seconds": 1800,
    }
    draft = service._save_decision(char, False, data, [fact], account_id=account, decide_image=False)[
        "post_id"
    ]
    tasks = TaskRuntime(service.store, lambda: [account, char["id"], char["version"], "edit"], None)
    register_dynamic_publication(tasks, service)
    task_id = str(uuid4())
    task = tasks.create(task_id, f"请发布动态草稿 ID {draft}")
    step = {
        "tool": "publish_dynamic_draft",
        "id": str(uuid4()),
        "call_id": "publish",
        "response_id": "turn",
        "arguments": {"post_id": draft},
        "revision": 1,
    }
    tasks._save(task, plan={"backend": "responses", "prior_goals": []}, steps=[step])
    await tasks._advance(tasks.current(task_id))
    approved = tasks.current(task_id)
    assert approved["status"] == "awaiting_approval" and not service.sent
    shown = approved["steps"][0]["approval"]["sources"]
    assert shown == [{"id": fact["id"], "type": "public_life_event", "text": fact["text"]}]
    monkeypatch.setattr(service, "_life_event_sources", lambda *a, **kw: [])
    assert not service._valid_sources(service._post(draft))
    assert not service.sent
