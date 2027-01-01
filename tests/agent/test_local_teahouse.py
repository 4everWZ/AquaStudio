"""Local board acceptance: scoped transactions and actual runtime inputs, never external endpoints."""

import asyncio
import sqlite3
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from tests.support.social_channels import direct, receive, set_access
from tests.support.social_channels import social_ready as social_ready
from tests.support.social_channels import social_studio as social_studio
from tuber_studio.agent.social.tea_activity import TeaActivity
from tuber_studio.agent.social.tea_board import TeaBoard
from tuber_studio.agent.social.tea_models import TeaAction, TeaGrant, TeaSeed
from tuber_studio.core.activity import ActivityContext
from tuber_studio.core.store import StoreConnection


@asynccontextmanager
async def slot(_):
    yield


@pytest.fixture
def system(tmp_path):
    time = [1_700_000_000.0]
    path = tmp_path / "local.sqlite"

    class Runtime:
        def __init__(self):
            self.store = StoreConnection(sqlite3.connect(path, check_same_thread=False))
            self.store.db.execute("CREATE TABLE IF NOT EXISTS private_notes(secret)")
            self.store.db.execute("INSERT INTO private_notes VALUES('CANARY_PRIVATE_OWNER_DM_482')")
            self.store.db.commit()
            self.scope = ["operator-account", "card-A", 1, None, "principal-1", 1]
            self.character = {
                "id": "card-A",
                "version": 1,
                "name": "Aqua",
                "private": "CANARY_PRIVATE_CARD_338",
            }
            self.tasks = SimpleNamespace(identity=lambda: self.scope)
            self.plugins = SimpleNamespace(
                get_registry=lambda domain: SimpleNamespace(is_enabled=lambda id: True)
            )
            self.world_state = SimpleNamespace(timezone=lambda: "UTC")
            self.live = SimpleNamespace(busy=False)
            self.operation_turns = SimpleNamespace(queues={"chat": [], "direct": []})
            self.answers = []
            self.prompts = []
            self.offline_generation = slot

            async def generate(messages, schema, **kwargs):
                self.prompts.append(messages)
                return self.answers.pop(0)

            self.operation_llm = SimpleNamespace(generate_json=generate, config={"base_url": "http://127.0.0.1:8000/v1"})

        def role(self, id, name):
            self.scope[1] = id
            self.scope[-1] += 1
            self.character = {"id": id, "name": name, "version": 1}

    runtime = Runtime()
    return runtime, TeaBoard(runtime, clock=lambda: time[0]), time, path


def seed(b, text, op, thread=""):
    return b.seed(TeaSeed(scope_token=b.scope()[2], request_id=op, text=text, thread=thread))


def act(b, kind, t, n):
    b.action(TeaAction(scope_token=b.scope()[2], kind=kind, thread=t, number=n))


def decision(text="片尾留半秒给最后一个鼓点。"):
    return {"choice": "reply", "text": text, "contribution": "给出收音点"}


def ctx(r):
    return ActivityContext(
        now=1,
        timezone="UTC",
        account_id=r.scope[0],
        character_id=r.character["id"],
        character_version=1,
        allowed=True,
    )


async def step(r, b):
    a = TeaActivity(r, b)
    await a.advance(ctx(r))
    if a.task:
        await a.task


async def test_owner_seed_reader_and_committed_visible_post_are_separate(system):
    r, b, when, _ = system
    assert b.overview()["policy"]["mode"] == "off"
    with pytest.raises(ValueError):
        seed(b, "片尾应该停在哪里？", "seed")
    b.configure_policy({"mode": "compose"})
    await step(r, b)
    assert not r.prompts
    root = seed(b, "片尾应该停在哪里？", "seed")
    t = root["thread"]
    assert root == seed(b, "片尾应该停在哪里？", "seed")
    with pytest.raises(ValueError):
        seed(b, "冒用操作编号", "seed")
    act(b, "bookmark", t, 1)
    r.answers.append(decision())
    await step(r, b)
    assert len(r.prompts) == 1 and "片尾应该停在哪里" in str(r.prompts[0])
    assert "CANARY_PRIVATE_" not in str(r.prompts)
    assert b.overview()["diary"] == [] and b.overview()["drafts"]
    act(b, "approve", t, 1)
    act(b, "approve", t, 1)
    assert [(p["kind"], p["n"], p["parent"]) for p in b.posts(t)] == [("owner", 1, 0), ("agent", 2, 1)]
    assert b.threads()[0]["bookmark"] == 1
    assert [p["n"] for p in b.overview()["diary"]] == [2]
    await step(r, b)
    assert len(r.prompts) == 1


async def test_revoked_during_inference_cannot_append_or_draft(system):
    r, b, _, _ = system
    b.configure_policy({"mode": "compose"})
    b.grant(TeaGrant(scope_token=b.scope()[2], enabled=True))
    t = seed(b, "局部假设", "q")["thread"]

    async def revoke(_):
        b.configure_policy({"mode": "read"})
        return decision("放弃正在生成的候选")

    await b.visit(revoke)
    assert b.overview()["drafts"] == [] and len(b.posts(t)) == 1 and not b.policy().auto_local
    await step(r, b)
    assert not r.prompts
    assert r.store.one("SELECT state FROM tea_visits")["state"] == "attempted"
    with pytest.raises(ValueError):
        b.grant(TeaGrant(scope_token=b.scope()[2], enabled=True))


async def test_real_second_role_restart_withdraw_duplicate_and_owner_cursor(system):
    r, b, when, path = system
    b.configure_policy({"mode": "compose", "interval_minutes": 1})
    b.grant(TeaGrant(scope_token=b.scope()[2], enabled=True))
    t = seed(b, "有什么收尾的小点子？", "s1")["thread"]
    r.answers.append(decision("CANARY_REMOVED_TEXT_901"))
    await step(r, b)
    act(b, "bookmark", t, 2)
    own_token = b.scope()[2]
    r.role("card-B", "邻居 B")
    b.configure_policy({"mode": "compose"})
    r.answers.append(decision("我可以试个反拍。"))
    await step(r, b)
    assert "CANARY_REMOVED_TEXT_901" in str(r.prompts[-1])
    assert b.overview()["drafts"][0]["source"] == 2
    with pytest.raises(ValueError):
        act(b, "withdraw", t, 2)
    with pytest.raises(ValueError):
        b.check(own_token)
    r.role("card-A", "Aqua")
    act(b, "withdraw", t, 2)
    when[0] += 86400
    r.role("card-B", "邻居 B")
    n = len(r.prompts)
    assert not b.overview()["drafts"] and b.threads()[0]["bookmark"] == 2
    with pytest.raises(ValueError):
        act(b, "approve", t, 2)
    await step(r, b)
    assert len(r.prompts) == n
    seed(b, "新录了收尾，听上去有点急。", "s2", t)
    r.answers.append({"choice": "quiet", "text": "", "contribution": ""})
    # Parent is a tombstone: do not turn a stale projection into new evidence.
    await step(r, b)
    assert all("CANARY_REMOVED_TEXT_901" not in str(m) for m in r.prompts[n:])
    seed(b, "后面的节奏已经按慢拍处理。", "s3", t)
    await step(r, b)
    assert len(r.prompts) == n + 1
    other_db = StoreConnection(sqlite3.connect(path, check_same_thread=False))
    old = r.store
    r.store = other_db
    reopened = TeaBoard(r, clock=lambda: when[0])
    await step(r, reopened)
    assert len(r.prompts) == n + 1 and reopened.threads()[0]["bookmark"] == 2
    assert "CANARY_REMOVED_TEXT_901" not in str(reopened.posts(t)) + str(reopened.overview())
    r.role("card-A", "Aqua")
    receipt = reopened.overview()["diary"][0]
    assert receipt["withdrawn"] and receipt["n"] == 2 and not receipt["body"]
    other_db.db.close()
    r.store = old


async def test_no_reply_on_own_or_frontend_busy_and_no_cross_operator(system):
    r, b, _, _ = system
    b.configure_policy({"mode": "compose"})
    first = seed(b, "这个线程属于主人的第一个工作区域", "s1")
    r.live.busy = True
    await step(r, b)
    assert not r.prompts
    r.live.busy = False
    r.operation_turns.queues["direct"] = ["a waiting message"]
    await step(r, b)
    assert not r.prompts
    r.operation_turns.queues["direct"] = []
    r.answers.append({"choice": "quiet", "text": "", "contribution": ""})
    await asyncio.gather(step(r, b), step(r, b))
    assert len(r.prompts) == 1 and len(b.posts(first["thread"])) == 1
    r.scope[-2] = "other-operator"
    assert not b.overview()["threads"]
    b.configure_policy({"mode": "compose"})
    assert b.posts(first["thread"]) == []


async def test_noncontributory_repetition_and_cadence(system):
    r, b, when, _ = system
    b.configure_policy({"mode": "compose", "interval_minutes": 60, "daily_limit": 2})
    b.grant(TeaGrant(scope_token=b.scope()[2], enabled=True))
    t = seed(b, "这个话题没有新信息。", "x")["thread"]
    r.answers.append(decision("这个话题没有新信息。"))
    await step(r, b)
    assert len(b.posts(t)) == 1
    seed(b, "后奏换成了钢琴。", "y", t)
    await step(r, b)
    assert len(r.prompts) == 1
    when[0] += 3600
    r.answers.append(decision("最后一拍让钢琴的踏板自然放开。"))
    await step(r, b)
    assert len(b.posts(t)) == 3 and b.posts(t)[-1]["label"] == "Aqua"


async def test_stale_source_events_cannot_republish_withdrawn_quoted_descendants(system):
    r, b, _, _ = system
    b.configure_policy({"mode": "compose"})
    b.grant(TeaGrant(scope_token=b.scope()[2], enabled=True))
    t = seed(b, "TITLE_CANARY_814", "original")["thread"]
    r.answers.append(decision("我曾读到 TITLE_CANARY_814，慢半拍过渡。"))
    await step(r, b)
    assert b.overview()["diary"][0]["n"] == 2
    act(b, "bookmark", t, 2)
    act(b, "withdraw", t, 1)
    with pytest.raises(ValueError):
        seed(b, "TITLE_CANARY_814", "original")
    await step(r, b)
    assert "TITLE_CANARY_814" not in str(b.overview()) + str(b.posts(t))
    assert b.overview()["diary"][0]["withdrawn"] and b.threads()[0]["bookmark"] == 2
    assert b.overview()["visibility"] == "local_private" and b.overview()["delivery"] == "committed_local"
    assert len(r.prompts) == 1


async def test_verified_owner_message_changes_board_and_outsider_does_not(ready):
    state, s, wire, _ = ready
    board = state.runtime.teahouse
    assert board.policy().mode == "off"
    key, _ = receive(s, direct())
    code = s.challenge(key).code
    s.ingest(s.connected("wire"), [direct("verify", code)])
    set_access(s, owner_commands=True)

    async def command(uid, text):
        _, mid = receive(s, direct(uid, text))
        await s.process(mid)
        return mid

    await command("read", "茶水间改为只读")
    assert board.policy().mode == "read"
    assert wire.calls and "只读" in wire.calls[-1].text
    await command("limit", "茶水间每日最多 2 次")
    assert board.policy().daily_limit == 2
    room, actor, _ = board.scope()
    ref = f"tea-policy:{room}:{actor}:{board.member()[0]}"
    plugin = state.runtime.plugins.get_registry("skill").get("teahouse_control")
    assert plugin.current_receipt(ref)["current"]["daily_limit"] == 2
    assert plugin.current_receipt("tea-policy:other:unknown:1") is None
    await command("grant", "茶水间自动回复")
    assert not board.policy().auto_local and "专用授权" in wire.calls[-1].text
    _, mid = receive(
        s, direct("stranger", "茶水间先审核").model_copy(update={"peer": "other", "sender": "other"})
    )
    await s.process(mid)
    assert board.policy().mode == "read"
    _, mid = receive(
        s,
        direct("group", "茶水间先审核").model_copy(
            update={"scope": "group", "peer": "room", "mentioned": True}
        ),
    )
    await s.process(mid)
    assert board.policy().mode == "read"
    set_access(s, owner_commands=False)
    await command("revoked", "茶水间先审核")
    assert board.policy().mode == "read"


async def test_real_agenda_selects_local_board_without_granting_platform_exploration(ready, monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from tuber_studio.agent.agenda.models import AgendaPolicy, AgendaUpdate

    state, social, _, _ = ready
    runtime = state.runtime
    board, agenda = runtime.teahouse, runtime.agenda
    plugin = agenda.registry.get("teahouse")
    inputs = []

    async def local_model(messages, schema, **kwargs):
        inputs.append(messages)
        return decision("片尾多留半拍等鼓点落下。")

    # Exercise the real priority lane and scheduler; only the network model response is isolated.
    assert not runtime.operations.policy()["enabled"]
    monkeypatch.setattr(runtime.operation_llm, "generate_json", local_model)
    monkeypatch.setattr(runtime.operation_llm, "config", {"base_url": "http://127.0.0.1:8000/v1"}, raising=False)
    board.configure_policy({"mode": "compose"})
    seed(board, "片尾的节奏？", "scheduler-seed")
    stamp = datetime(2026, 12, 21, 12, 0, tzinfo=ZoneInfo(agenda.timezone_provider())).timestamp()
    # The scheduler's own wake-up must observe the same business time as apply and tick.
    monkeypatch.setattr("tuber_studio.agent.agenda.service.time", SimpleNamespace(time=lambda: stamp))
    modes = {m.id: "off" for m in agenda.registry.list_meta() if m.id != "teahouse"}
    revision = agenda.status(now=stamp).revision
    await agenda.apply(
        AgendaUpdate(revision=revision, policy=AgendaPolicy(enabled=True, modes=modes)), now=stamp
    )
    detail = agenda.status(now=stamp)
    assert plugin.task is not None, (
        detail.reason,
        [x.model_dump() for x in detail.activities if x.id == "teahouse"],
        plugin.inspect(agenda._scope(stamp)[1]),
    )
    await plugin.task
    assert len(inputs) == 1 and len(board.overview()["drafts"]) == 1
    assert not agenda.permits("exploration")
    await agenda.tick(now=stamp + 5)
    assert len(inputs) == 1 and board.overview()["diary"] == []


async def test_failed_model_attempt_is_charged_even_after_process_restart(system):
    r, b, when, _ = system
    b.configure_policy({"mode": "compose", "daily_limit": 1, "interval_minutes": 1})
    root = seed(b, "失败之后能否克制重试？", "start")["thread"]

    async def broken(_):
        raise TimeoutError("fixture")

    with pytest.raises(TimeoutError):
        await b.visit(broken)
    assert b.overview()["diary"] == [] and b.overview()["drafts"] == []
    reopened = TeaBoard(r, clock=lambda: when[0])
    when[0] += 61
    seed(reopened, "换一个新话题也要遵守今日预算。", "second")
    assert reopened.candidate() is None
    assert [p["kind"] for p in reopened.posts(root)] == ["owner"]


def test_local_receipt_does_not_become_public_memory(system):
    r, b, _, _ = system
    b.configure_policy({"mode": "read"})
    t = seed(b, "不是公域事实", "a")["thread"]
    act(b, "bookmark", t, 1)
    b.configure_policy({"mode": "off"})
    assert b.threads()[0]["bookmark"] == 1
    with pytest.raises(ValueError):
        seed(b, "不能自动继续", "b", t)
    assert not r.store.one(
        "SELECT name FROM sqlite_master WHERE name IN ('social_messages','agent_heartbeat_pulses')"
    )


async def test_private_board_does_not_forward_to_external_provider_or_stale_account(system):
    r, b, _, _ = system
    b.configure_policy({"mode": "compose"})
    seed(b, "ISOLATED_PRIVATE_BOARD_CANARY", "q")
    r.operation_llm.config = {"base_url": "https://example.invalid/v1"}
    await step(r, b)
    assert not r.prompts and b.candidate()
    r.operation_llm.config = {"base_url": "http://127.0.0.1:8000/v1"}

    @asynccontextmanager
    async def changed_account(_):
        # The attempt has entered the resource lane but the original scope has changed.
        r.scope[0] = "another-account"
        yield

    r.offline_generation = changed_account
    activity = TeaActivity(r, b)
    await activity.advance(ctx(r))
    with pytest.raises(ValueError, match="授权变化"):
        await activity.task
    assert not r.prompts
    assert b.overview()["threads"] == []
    r.scope[0] = "operator-account"
    assert b.overview()["drafts"] == [] and b.overview()["diary"] == []
