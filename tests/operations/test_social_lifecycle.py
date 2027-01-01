"""Local TCP/SQLite acceptance with controlled native read and send replies, no real platform writes."""
import asyncio
import json
import sqlite3
import time
from uuid import uuid4

import httpx
import pytest

from evaluations.agent.creative_browser import server
from tests.support.fake_comment_assignment import Channel, bind_studio
from tuber_studio.agent.memory_organizer import MemorySuggestion
from tuber_studio.agent.memory_organizer import recall as private_recall
from tuber_studio.agent.memory_organizer.owner_memory import read_stamp
from tuber_studio.agent.social.models import OpenThread, SocialAccess, Update
from tuber_studio.app import create_app
from tuber_studio.core.comment_lifecycle import remember_withdrawal
from tuber_studio.core.contact_restrictions import contact_restriction
from tuber_studio.core.errors import NativeCommentWithdrawn
from tuber_studio.core.store import StoreConnection
from tuber_studio.operations.channels.comments.timeline import (
    assert_no_current_reply,
    comment_thread,
    observe_thread,
    operator_reply,
    read_scoped_thread,
    scoped_thread_context,
)
from tuber_studio.persona.context.tools import RecentAnecdotesTool
from tuber_studio.persona.memory.fts_index import EpisodicFtsIndex
from tuber_studio.persona.memory.recall import recall_history
from tuber_studio.plugins.bilibili.backend.browsing import BrowsingAdapter
from tuber_studio.plugins.telegram.backend import TelegramChannel

BV = "BV1d8pU6xEZX"
TARGET = {"resource_type": "video", "type": 1, "bvid": BV, "oid": "42",
          "root": "100", "parent": "100", "recipient": "70", "source_text": "问题"}
TOKEN = "isolated-social-lifecycle"


def entry(cid, author, text, root="100", parent="0"):
    return {"comment_id": cid, "thread_id": root, "parent_comment_id": parent,
            "platform_user_id": author, "content": text, "created_at": time.time()}


def native(entry):
    return {
        "rpid": int(entry["comment_id"]), "root": 0 if entry["comment_id"] == entry["thread_id"] else int(entry["thread_id"]),
        "parent": int(entry["parent_comment_id"]), "member": {"mid": int(entry["platform_user_id"]), "uname": "fixture"},
        "content": {"message": entry["content"]}, "ctime": int(entry["created_at"]),
    }


def native_response(data, code=0):
    return httpx.Response(200, json={"code": code, "data": data})


async def test_native_withdrawal_current_projection_and_same_account_replacement(settings, monkeypatch):
    monkeypatch.setenv("TUBER_ADMIN_TOKEN", TOKEN)
    settings.admin_token = TOKEN
    fake = Channel()
    app = create_app(settings, adapter=fake)
    source, old, replacement = entry("100", "70", "问题"), entry("101", "100", "撤回检索词", parent="100"), entry("102", "100", "新回复", parent="100")
    other_source, other_reply = entry("200", "71", "不同楼", root="200"), entry("201", "100", "不同楼回复", root="200", parent="200")
    mode, account = "missing", 100
    calls = []

    def handle(request):
        calls.append((request.method, request.url.path, request.url.params.get("seek_rpid")))
        assert request.method == "GET"
        if request.url.path.endswith("/nav"):
            return native_response({"mid": account, "wbi_img": {
                "img_url": "https://i0.hdslb.com/bfs/wbi/7cd084941338484aae1ad9425b84077c.png",
                "sub_url": "https://i0.hdslb.com/bfs/wbi/4932caff0ff746eab6f01bf08b70ac45.png",
            }})
        if request.url.path.endswith("/reply/reply"):
            if mode == "root-withdrawn":
                return native_response({}, code=12022)
            items = [native(replacement)] if mode == "replacement" else []
            return native_response({"root": native(source), "replies": items, "page": {"count": len(items), "size": 20}})
        assert request.url.path.endswith("/reply/wbi/main") and request.url.params["seek_rpid"] == "101"
        if mode == "permission":
            return httpx.Response(403)
        if mode == "withdrawn" and request.headers.get("cookie"):
            return native_response({}, code=12022)
        return native_response({"replies": []})

    reader = BrowsingAdapter({"sessdata": "fixture-session", "csrf": "fixture-csrf"})
    original = reader.client
    reader.client = httpx.AsyncClient(base_url=original.base_url, headers=original.headers, cookies=original.cookies,
                                      transport=httpx.MockTransport(handle), follow_redirects=False)
    await original.aclose()
    reader._read_spacing = 0
    fake.verify_publication = reader.verify_publication
    try:
        async with server(app) as url, httpx.AsyncClient(base_url=url, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
            state = app.state
            bind_studio(state, fake, monkeypatch)
            actor = state.runtime.character
            store = state.store
            row = {"account_id": "100", "character_id": actor["id"], "character_version": actor["version"], "id": "isolated"}
            scope = {"store": store, "character_id": actor["id"]}
            observe_thread(store, row, BV, [source, old, other_source, other_reply], via="isolated")
            observe_thread(store, row | {"account_id": "999"}, BV, [source, old | {"platform_user_id": "999"}], via="isolated")
            receipt = {"code": 0, "rpid": "101", "published_at": time.time()}
            store.execute(
                "INSERT INTO browsing_intents(id,account_id,character_id,character_version,source_key,kind,status,text,target,receipt,visibility,updated_at) "
                "VALUES(?,?,?,?,?,'reply_public','published',?,?,?,?,?)",
                ("old", "100", actor["id"], actor["version"], "original", old["content"], json.dumps(TARGET), json.dumps(receipt), "public_visible", time.time()),
            )
            index = EpisodicFtsIndex(store)
            index.rebuild_from_store()
            assert index.search("撤回检索词", account_id="100", character_id=actor["id"], scope="public", days=None)
            endpoint = "/api/v1/operations/intents/old/verify-visibility"
            for result_mode, auth_account in [("missing", 100), ("permission", 100), ("withdrawn", 999)]:
                mode, account = result_mode, auth_account
                response = await client.post(endpoint)
                assert response.status_code == 200, response.text
                if auth_account != 100:
                    assert response.json()["visibility"] == "check_failed"
                    assert "native_withdrawal" not in response.json()["visibility_detail"]
                assert operator_reply([source], TARGET, "100", **scope)["comment_id"] == "101"
                assert not store.one("SELECT 1 FROM sqlite_master WHERE name='comment_withdrawals'")
            mode, account = "withdrawn", 100
            response = await client.post(endpoint)
            assert response.status_code == 200, response.text
            body = response.json()
            assert body["status"] == "published" and body["receipt"] == receipt
            assert body["visibility"] == "not_found"
            assert operator_reply([source], TARGET, "100", **scope) is None
            assert operator_reply([source], TARGET, "999", **scope)["comment_id"] == "101"
            assert operator_reply([other_source], TARGET | {"root": "200", "parent": "200"}, "100", **scope)["comment_id"] == "201"
            # A late positive scan cannot revive the same withdrawn native ID.
            observe_thread(store, row, BV, [source, old], via="late")
            assert operator_reply([source, old], TARGET, "100", **scope) is None
            history = {item["comment_id"]: item for item in comment_thread(
                store, BV, "100", account_id="100", character_id=actor["id"])["comments"]}
            assert history["101"]["withdrawn"] and history["101"]["publication"] == "confirmed"
            assert not index.search("撤回检索词", account_id="100", character_id=actor["id"], scope="public", days=None)
            context = scoped_thread_context(store, row, source, [source, old], TARGET)
            assert all(item["comment_id"] != "101" for item in context["timeline"])
            # Old intent remains consumed; deletion alone cannot authorize a repeat.
            assert state.browsing.publication.source_intent(row, "original")["status"] == "published"
            mode = "replacement"
            live = await reader.read_video_thread(TARGET)
            observe_thread(store, row, BV, live["items"], via="revisit")
            assert operator_reply(live["items"], TARGET, "100", **scope)["comment_id"] == "102"
            with pytest.raises(ValueError, match="同账号回复"):
                assert_no_current_reply(store, "100", actor["id"], TARGET)
            # One native root withdrawal must invalidate all newly active downstream uses, not just publication.
            from tuber_studio.agent.skills.creation.audience import assert_feedback_source, observed_feedback
            from tuber_studio.core.observations import ObservationItem
            from tuber_studio.core.video_creation import Creator
            from tuber_studio.operations.kernel.closeout_material import (
                closeout_dynamic_sources,
                public_period_brief,
            )
            from tuber_studio.persona.memory.account_feedback import project_account_feedback
            from tuber_studio.persona.memory.observations import ObservationLedger
            observe_thread(store, row, BV, [source, other_source], via="own_comment", resource_author_uid="100")
            observe_thread(store, row | {"account_id": "999"}, BV, [source], via="own_comment", resource_author_uid="999")
            creator = Creator("100", actor["id"], actor["version"])
            topics = {x.feedback_binding["comment_id"]: x for x in observed_feedback(store, creator, time.time()).values()}
            assert set(topics) == {"100", "200"}
            # The Inbox observation plugin intentionally skips already replied floors; exercise the shared
            # read-back of a previously recorded observation instead, with verified native provenance.
            ledger = ObservationLedger(store)
            facts = {}
            for item in (source, other_source):
                cid = item["comment_id"]
                projection = project_account_feedback(store, {"kind": "own_post_followup", "scope": "public",
                    "fictional": False, "account_id": "100", "character_id": actor["id"],
                    "evidence": {"bvid": BV, "comment_id": cid, "root_id": item["thread_id"],
                                 "author_uid": item["platform_user_id"], "verbatim_excerpt": item["content"]},
                    "surface_policy": "proactive_eligible"})
                assert projection["evidence"]["account_feedback_verified"]
                fact = ObservationItem.model_validate(projection | {"id": f"fixture-feedback:{cid}",
                    "source_plugin_id": "bilibili_sightings", "title": "观众反馈", "self_relevance": .8, "novelty": .7,
                    "dedup_key": f"native-feedback:{cid}", "occurred_at": time.time(), "observed_at": time.time()})
                facts[cid] = fact
                ledger.record(fact)
            now = time.time()
            store.execute("INSERT INTO browsing_rounds(id,account_id,character_id,character_version,status,preview,created_at,updated_at) "
                          "VALUES(?,?,?,?,?,?,?,?)", ("withdraw-cross-chain", "100", actor["id"], actor["version"], "completed", 0, now-180, now-10))
            for identity, root_id, rpid, author in [("withdraw-target", "100", "102", "70"), ("still-valid", "200", "201", "71")]:
                dst = TARGET | {"root": root_id, "parent": root_id, "recipient": author}
                store.execute("INSERT INTO browsing_intents(id,account_id,character_id,character_version,status,source_pipeline,auto_authorized,"
                              "receipt,text,kind,target,source_key,round_id,visibility,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                              (identity, "100", actor["id"], actor["version"], "published", "discovery", 1,
                               json.dumps({"rpid": rpid, "published_at": now-60}), "已有回执的正文", "reply_public", json.dumps(dst), identity,
                               "withdraw-cross-chain", "public_visible", now-100, now-60))
            run = {"id": "cross-chain", "account_id": "100", "character_id": actor["id"], "character_version": actor["version"],
                   "period_timezone": "Asia/Taipei", "period_start_at": now-180, "period_end_at": now}
            before = public_period_brief(store, run)
            assert {x["id"] for x in closeout_dynamic_sources(before)} >= {f"public_reply:{BV}:102", f"public_reply:{BV}:201"}
            mode = "root-withdrawn"
            with pytest.raises(NativeCommentWithdrawn):
                await read_scoped_thread(store, reader.read_video_thread, TARGET, TARGET | {"account_id": "100"})
            assert operator_reply(live["items"], TARGET, "100", **scope) is None
            assert operator_reply([other_source], TARGET | {"root": "200", "parent": "200"}, "100", **scope)["comment_id"] == "201"
            retained = observed_feedback(store, creator, time.time())
            assert set(retained) == {topics["200"].id}
            with pytest.raises(ValueError, match="原楼"):
                assert_feedback_source(store, creator, topics["100"].id, topics["100"].feedback_binding)
            assert_feedback_source(store, creator, topics["200"].id, topics["200"].feedback_binding)
            assert observed_feedback(store, Creator("999", actor["id"], actor["version"]), time.time())
            revoked = ObservationLedger.lookup(store, facts["100"].id)
            assert not revoked["evidence"]["account_feedback_verified"] and revoked["surface_policy"] == "digest_only"
            assert ObservationLedger.lookup(store, facts["200"].id)["evidence"]["account_feedback_verified"]
            assert store.one("SELECT plain_fact FROM observation_items WHERE id=?", (facts["100"].id,))["plain_fact"] == facts["100"].plain_fact
            after = public_period_brief(store, run)
            assert after["accepted_comments"] == before["accepted_comments"] == 2
            assert after["public_comments"] == before["public_comments"] == 2
            assert {x["id"] for x in closeout_dynamic_sources(after)} == {f"public_reply:{BV}:201"}
            assert not fake.sent
    finally:
        await reader.close()


async def test_telegram_native_contact_stop_is_persistent_and_scoped(settings, monkeypatch):
    monkeypatch.setenv("TUBER_ADMIN_TOKEN", TOKEN)
    settings.admin_token = TOKEN
    fake = Channel()
    app = create_app(settings, adapter=fake)
    sends = []

    def handle(request):
        method = request.url.path.rsplit("/", 1)[-1]
        if method == "getMe":
            return httpx.Response(200, json={"ok": True, "result": {"id": 99001, "is_bot": True,
                                 "username": "aqua_fixture_bot", "first_name": "fixture"}})
        if method == "getUpdates":
            return httpx.Response(200, json={"ok": True, "result": []})
        assert method == "sendMessage"
        packet = json.loads(request.content)
        peer = str(packet["chat_id"])
        sends.append(peer)
        if peer == "5001":
            return httpx.Response(403, json={"ok": False, "error_code": 403, "description": "Forbidden: bot was blocked by the user"})
        if peer == "5002" and sends.count(peer) == 1:
            return httpx.Response(403, json={"ok": False, "error_code": 403, "description": "Forbidden: generic permission"})
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 888, "chat": {"id": int(peer)}}})

    async with server(app) as url, httpx.AsyncClient(base_url=url, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        bind_studio(app.state, fake, monkeypatch)
        social = app.state.runtime.social
        native = social.registry.get("telegram")
        native.http = TelegramChannel(httpx.MockTransport(handle)).http
        await social.login("telegram", {"bot_token": "123456:ABCDEF_valid_bot_token_123456"})
        policy = social.policy()
        policy.channels["telegram"] = SocialAccess(capabilities=["direct", "proactive_direct"])
        social.save_policy(Update(revision=social.revision(), policy=policy))
        for peer in ("5001", "5002", "5003"):
            social.open_thread("telegram", OpenThread(scope="direct", peer=peer))
        keys = {item.peer: item.id for item in social.overview().conversations}
        async def send(peer, request_id):
            return await client.post(f"/api/v1/operations/social/conversations/{keys[peer]}/send",
                                     json={"request_id": request_id, "text": "fixture"})
        assert (await send("5001", "block-first")).status_code == 200
        assert contact_restriction(app.state.store, "telegram", "99001", "5001", "telegram") == {"reason": "blocked"}
        assert (await send("5001", "block-second")).status_code == 409
        assert (await send("5002", "generic-first")).status_code == 200
        assert not contact_restriction(app.state.store, "telegram", "99001", "5002", "telegram")
        assert (await send("5002", "generic-second")).status_code == 200
        assert (await send("5003", "other")).status_code == 200
        assert sends == ["5001", "5002", "5002", "5003"]
        assert not contact_restriction(app.state.store, "telegram", "different-account", "5001", "telegram")
        # A policy update cannot erase the factual block.
        social.save_policy(Update(revision=social.revision(), policy=social.policy()))
        assert (await send("5001", "still-blocked")).status_code == 409
        assert sends.count("5001") == 1 and not fake.sent
        database = app.state.store.db.execute("PRAGMA database_list").fetchone()["file"]
    # Reopen the actual SQLite file after the real local service has shut down.
    restored = StoreConnection(sqlite3.connect(database))
    try:
        assert contact_restriction(restored, "telegram", "99001", "5001", "telegram") == {"reason": "blocked"}
        assert not contact_restriction(restored, "telegram", "99001", "5002", "telegram")
    finally:
        restored.close()

async def test_withdrawn_root_retires_existing_derived_current_projections(settings, monkeypatch):
    """Native withdrawal invalidates existing notes, legacy incidents and already prepared material."""
    monkeypatch.setenv("TUBER_ADMIN_TOKEN", TOKEN)
    settings.admin_token = TOKEN
    fake = Channel()
    app = create_app(settings, adapter=fake)
    calls = []

    def handle(request):
        calls.append(request.url.path)
        if request.url.path.endswith("/nav"):
            return native_response({"mid": 100})
        assert request.url.path.endswith("/reply/reply")
        return native_response({}, code=12022)

    reader = BrowsingAdapter({"sessdata": "fixture-session", "csrf": "fixture-csrf"})
    original = reader.client
    reader.client = httpx.AsyncClient(base_url=original.base_url, headers=original.headers,
                                      cookies=original.cookies, transport=httpx.MockTransport(handle))
    await original.aclose()
    reader._read_spacing = 0
    try:
        async with server(app) as url, httpx.AsyncClient(base_url=url, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
            state = app.state
            bind_studio(state, fake, monkeypatch)
            state.browsing.discovery.remember_account("100")
            runtime, store = state.runtime, state.store
            char = runtime.character
            scope = runtime.memory_organizer.scope()
            other = ("999", *scope[1:])
            assert scope[0] == "100"
            memory = runtime.daily_memory
            source, old = entry("100", "70", "独特原评"), entry("101", "71", "独特跟评", parent="100")
            unaffected = entry("200", "72", "独立原评", root="200")

            def save(account_scope, floor, cid, text):
                href = f"https://www.bilibili.com/video/{BV}#reply{cid}"
                item = {"key": f"thread:{BV}:{floor}", "kind": "experience", "source_kind": "comment",
                        "at": time.time(), "text": text,
                        "anchor": {"resource": BV, "root_id": floor, "comment_id": cid},
                        "references": [{"href": href, "comment_id": cid, "text": text, "author_uid": "71"}]}
                suggestion = MemorySuggestion(action="add", existing_id=None, headline=text, note=text, tags=["独特"])
                assert memory.save_organized(account_scope, item, suggestion, None)
                note = next(row for row in memory.organized(account_scope) if row["quote"] == text)
                return note, item, suggestion

            note, draft_source, suggestion = save(scope, "100", "101", old["content"])
            other_note, _, _ = save(other, "100", "101", old["content"])
            unaffected_note, _, _ = save(scope, "200", "200", unaffected["content"])
            legacy = memory.record_public_incident(
                *scope[1:], incident_key="fixture-root", highlight_date=memory.business_date(time.time()),
                headline="独特原评", anecdote="独特原评的经历",
                public_sources=[{"bvid": BV, "thread_id": "100", "comment_id": "100", "quote": source["content"]}],
                tags=["独特"],
            )
            partial = memory.record_public_incident(
                *scope[1:], incident_key="fixture-multiple", highlight_date=memory.business_date(time.time()),
                headline="不同楼的横向记录", anecdote="独立与旧原评",
                public_sources=[
                    {"bvid": BV, "thread_id": "100", "comment_id": "100", "quote": source["content"]},
                    {"bvid": BV, "thread_id": "200", "comment_id": "200", "quote": unaffected["content"]},
                ],
            )
            legacy_copy = runtime.unified_memory.add_memory(
                "独特原评的经历", scope="public", character_id=scope[1], source="legacy_daily_highlights",
                memory_id=f"mig:dh:{legacy}", source_key=f"mig:dh:{legacy}",
            )
            round_row = {"account_id": "100", "character_id": char["id"], "character_version": char["version"], "id": "fixture"}
            observe_thread(store, round_row, BV, [source, old, unaffected], via="isolated")
            observe_thread(store, round_row | {"account_id": "999"}, BV, [source, old], via="isolated")
            # The actual work-memory path recalls floor-bound original material.
            from tuber_studio.operations.kernel.work_memory import project_work_memory
            bound = project_work_memory(state.browsing.decisions, round_row, char, {
                "thread": {"target": {"bvid": BV, "root": "100", "parent": "101"},
                           "source": {"comment_id": "101", "text": "独特原评", "author_uid": "71"}},
            })
            assert any(item["id"] == f"incident:{legacy}" for item in bound["own_public_experiences"])
            audit = bound["_memory_audit"]
            assert audit["daily_highlights"]
            runtime.validate_memory_delivery(audit)
            candidates = {row["id"]: row for row in state.dynamics._sources()}
            ids = [f"organized:{note['id']}", f"incident:{legacy}"]
            prepared = {"character_id": scope[1], "character_version": scope[2],
                        "sources": [candidates[id_] for id_ in ids]}
            assert state.dynamics._valid_sources(prepared)
            prepared_partial = prepared | {"sources": [candidates[f"incident:{partial}"]]}
            assert state.dynamics._valid_sources(prepared_partial)
            assert memory.context(char, "独特", video_id=BV, thread_id="100", account_id="100")
            assert memory.recall_organized(scope, "comment", "独特跟评", resource=BV, thread="100")
            assert legacy_copy["id"] in {row["id"] for row in runtime.unified_memory.for_prompt("public", character_id=scope[1], account_id="100")}

            # Actual native read path, bound account verification, durable SQLite.
            with pytest.raises(NativeCommentWithdrawn):
                await read_scoped_thread(store, reader.read_video_thread, TARGET, TARGET | {"account_id": "100"})
            assert calls == ["/x/v2/reply/reply", "/x/web-interface/nav"]
            assert store.one("SELECT comment_id FROM comment_withdrawals WHERE account_id='100'")["comment_id"] == "100"
            observe_thread(store, round_row, BV, [source, old], via="late")
            # All saved rows remain inspectable, but no current propagation.
            stored = memory.organized(scope, item_id=note["id"])[0]
            assert stored["quote"] == old["content"] and stored["source_withdrawn"] and not stored["public_memory"]
            assert not stored["channels"] and memory.owner_projection(stored) is None
            assert memory.organized(other, item_id=other_note["id"])[0]["public_memory"]
            assert memory.organized(scope, item_id=unaffected_note["id"])[0]["public_memory"]
            assert not memory.save_organized(scope, draft_source, suggestion, None)
            assert memory.context(char, "独特", video_id=BV, thread_id="100", account_id="100") == []
            assert memory.context(char, "独特", video_id=BV, thread_id="100", account_id="999")
            assert not memory.recall_organized(scope, "comment", "独特跟评", resource=BV, thread="100")
            assert not memory.lookup_source(scope, "operator", draft_source["key"])
            for channel in ("live", "dynamic"):
                assert not any(row["id"] == note["id"] for row in memory.recall_organized(scope, channel, "独特跟评"))
            recent = RecentAnecdotesTool(memory).execute(
                {"text": "独特原评"}, {"character": char, "memory_account": "100"})
            assert not any(item.get("id") == f"incident:{legacy}" for item in recent)
            result = recall_history(store, query="独特原评", scope="public", character_id=scope[1],
                                    account_id="100", include_chat=False)
            assert not any(item["id"] in {f"highlight:{note['id']}", f"highlight:{legacy}"} for item in result["items"])
            assert legacy_copy["id"] not in {row["id"] for row in runtime.unified_memory.for_prompt("public", character_id=scope[1], account_id="100")}
            assert legacy_copy["id"] in {row["id"] for row in runtime.unified_memory.for_prompt("public", character_id=scope[1], account_id="999")}
            assert runtime.unified_memory.get(legacy_copy["id"])["content"] == legacy_copy["content"]
            assert not any(row["id"] in ids for row in state.dynamics._sources(bound_ids=ids))
            assert not state.dynamics._valid_sources(prepared)
            partial_current = next(row for row in state.dynamics._sources()
                                   if row["id"] == f"incident:{partial}")
            assert [ref["comment_id"] for ref in partial_current["public_sources"]] == ["200"]
            assert not state.dynamics._valid_sources(prepared_partial)
            recalled_partial = next(item for item in recall_history(
                store, query="独立原评", scope="public", character_id=scope[1], account_id="100",
                include_chat=False)["items"] if item["id"] == f"highlight:{partial}")
            assert "独立原评" in recalled_partial["text"] and "独特原评" not in recalled_partial["text"]
            with pytest.raises(ValueError, match="公开记忆已变更"):
                runtime.validate_memory_delivery(audit)
            # Independent legacy-only late admission, not rescued by another
            # invalid saved or organized dependency.
            with pytest.raises(ValueError, match="公开经历来源"):
                runtime.validate_memory_delivery(audit | {"public_saved": {}, "organized_memory": []})
            with pytest.raises(ValueError, match="记忆已变更"):
                memory.validate_organized(scope, "comment", [memory.organized_reference(note)])
            response = await client.get("/api/v1/persona/daily-memory")
            assert response.status_code == 200
            report = response.json()
            assert any(item["id"] == legacy for item in report["highlights"])
            historic = next(item for item in report["organized"] if item["id"] == note["id"])
            assert historic["visibility"] == "withdrawn" and not historic["channels"]
            assert next(item for item in report["highlights"] if item["id"] == legacy)["source_withdrawn"]
            assert not any(item.get("id") == note["id"] for group in report["summary"] for item in group["notes"])
            assert not fake.sent
    finally:
        await reader.close()


async def test_explicit_legacy_recall_native_withdrawal(settings, monkeypatch):
    monkeypatch.setenv("TUBER_ADMIN_TOKEN", TOKEN)
    settings.admin_token = TOKEN
    fake = Channel()
    app = create_app(settings, adapter=fake)
    marker = "岛上独特原评藏了火山"
    late_marker, late_error = "", None
    model_entered, finish_model = asyncio.Event(), asyncio.Event()

    async def assistant(messages, schema, **options):
        if schema["title"] == "FrontDialogueReply":
            text = messages[-2]["content"]
            mark = "以下是本轮已经取得的读取回执："
            return {
                "reply_markdown": json.loads(text.split(mark, 1)[1])["summary"]
                if mark in text
                else "测试回复"
            }
        assert schema["title"] == "TurnRoute", schema["title"]
        msg = json.loads(messages[-1]["content"])["message"]
        return {"route": "instant_read", "action": "recall_experience", "topic": msg.removeprefix("帮我回忆")}

    monkeypatch.setattr(app.state.runtime.llm, "generate_assistant_json", assistant, raising=False)
    from tuber_studio.agent.chat import front_dialogue
    model = front_dialogue._generate_plain_text

    async def late_model(provider, messages, **options):
        for message in messages:
            text = message.get("content", "")
            mark = "以下是本轮已经取得的读取回执："
            if late_marker and isinstance(text, str) and mark in text and late_marker in text.split(mark, 1)[1]:
                model_entered.set()
                await finish_model.wait()
                if late_error:
                    raise late_error("controlled provider failure")
                break
        return await model(provider, messages, **options)

    monkeypatch.setattr(front_dialogue, "_generate_plain_text", late_model)
    calls = []

    def handle(req):
        calls.append(req.url.path)
        if req.url.path.endswith("/nav"):
            return native_response({"mid": 100})
        assert req.url.path.endswith("/reply/reply")
        return native_response({}, code=12022)

    reader = BrowsingAdapter({"sessdata": "fixture-session", "csrf": "fixture-csrf"})
    original = reader.client
    reader.client = httpx.AsyncClient(
        base_url=original.base_url,
        headers=original.headers,
        cookies=original.cookies,
        transport=httpx.MockTransport(handle),
    )
    await original.aclose()
    reader._read_spacing = 0
    try:
        async with (
            server(app) as url,
            httpx.AsyncClient(base_url=url, headers={"Authorization": f"Bearer {TOKEN}"}) as client,
        ):
            state = app.state
            bind_studio(state, fake, monkeypatch)
            state.browsing.discovery.remember_account("100")
            runtime, store = state.runtime, state.store
            char = runtime.character
            memory = runtime.daily_memory
            scope = runtime.memory_organizer.scope()
            legacy = memory.record_public_incident(
                *scope[1:],
                incident_key="review-late-native-root",
                highlight_date=memory.business_date(time.time()),
                headline=marker,
                anecdote=marker,
                public_sources=[{"bvid": BV, "thread_id": "100", "comment_id": "100", "quote": marker}],
            )
            saved = runtime.unified_memory.add_memory(
                marker, scope="public", character_id=scope[1], source="legacy_daily_highlights",
                memory_id=f"mig:dh:{legacy}", source_key=f"mig:dh:{legacy}",
            )
            owner_saved = runtime.unified_memory.add_memory(
                marker, scope="owner", character_id=scope[1], source="legacy_daily_highlights",
                memory_id=f"mig:dh:owner:{legacy}", source_key=f"mig:dh:{legacy}",
            )
            from tuber_studio.persona.memory.projection import automatic_public_memory
            audit = automatic_public_memory(runtime, scope, "comment").audit
            assert saved["id"] in audit["public_saved"]["items"]
            runtime.validate_memory_delivery(audit, historical=True)
            owner_audit = {"owner_saved": {"account_id": scope[0], "ids": [owner_saved["id"]]}}
            runtime.validate_memory_delivery(owner_audit, historical=True)
            observe_thread(
                store,
                {
                    "account_id": "100",
                    "character_id": char["id"],
                    "character_version": char["version"],
                    "id": "review",
                },
                BV,
                [entry("100", "70", marker)],
                via="isolated",
            )
            path = "/api/v1/agent/chat"

            async def recall(topic=marker):
                rid = str(uuid4())
                x = await client.post(path, json={"request_id": rid, "message": "帮我回忆" + topic})
                assert x.status_code == 200, x.text
                return rid, x.json()["reply_text"]

            rid, before = await recall()
            assert marker in before
            with pytest.raises(NativeCommentWithdrawn):
                await read_scoped_thread(
                    store, reader.read_video_thread, TARGET, TARGET | {"account_id": "100"}
                )
            assert calls == ["/x/v2/reply/reply", "/x/web-interface/nav"]
            assert (
                store.one("SELECT comment_id FROM comment_withdrawals WHERE account_id='100'")["comment_id"]
                == "100"
            )
            report = (await client.get("/api/v1/persona/daily-memory")).json()
            assert next(x for x in report["highlights"] if x["id"] == legacy)["source_withdrawn"]
            prior = await client.get(f"{path}/turns/{rid}")
            assert prior.status_code == 200, prior.text
            rid2, fresh = await recall()
            assert marker not in fresh and marker not in prior.json()["reply_text"]
            with pytest.raises(ValueError, match="公开记忆来源已撤回"):
                runtime.validate_memory_delivery(audit, historical=True)
            with pytest.raises(ValueError, match="记忆来源已撤回"):
                runtime.validate_memory_delivery(owner_audit, historical=True)
            historic = store.one("SELECT result FROM operator_chat_turns WHERE request_id=?", (rid,))
            assert marker in json.loads(historic["result"])["reply_text"]

            other = "另一楼独特磁场"
            memory.record_public_incident(
                *scope[1:],
                incident_key="review-other",
                highlight_date=memory.business_date(time.time()),
                headline=other,
                anecdote=other,
                public_sources=[{"bvid": BV, "thread_id": "200", "comment_id": "200", "quote": other}],
            )
            assert other in (await recall(other))[1]
            fake.account = "999"
            state.browsing.discovery.remember_account("999")
            assert scope[0] != runtime.memory_organizer.scope()[0]
            assert marker in (await recall())[1]
            fake.account = "100"
            state.browsing.discovery.remember_account("100")
            assert marker not in (await recall())[1]

            # Independent owner note has no comment association. Its wording
            # alone must NOT create a withdrawal link.
            note = "独立无链接的火山说明"
            memory.record_highlight(
                *scope[1:],
                memory.business_date(time.time()),
                "community_meme",
                note,
                note,
                note,
                source_ref="operator-public:fixture",
                operator_confirmed=True,
            )
            assert note in (await recall(note))[1]

            # Actual owner-memory API and an already-read recall receipt retain
            # the same revision after native deletion; the source check, not
            # a fabricated revision update, must stop further use.
            source = {
                "key": f"thread:{BV}:300",
                "kind": "experience",
                "source_kind": "comment",
                "at": time.time(),
                "text": "独特的潮汐观点",
                "anchor": {"resource": BV, "root_id": "300", "comment_id": "300"},
                "references": [
                    {
                        "href": f"https://www.bilibili.com/video/{BV}#reply300",
                        "comment_id": "300",
                        "text": "独特的潮汐观点",
                        "author_uid": "72",
                    }
                ],
            }
            proposal = MemorySuggestion(
                action="add", existing_id=None, headline=source["text"], note=source["text"], tags=["潮汐"]
            )
            assert memory.save_organized(scope, source, proposal, None)
            row = next(r for r in memory.organized(scope) if r["quote"] == source["text"])
            use = {"ids": [row["id"]], "stamp": read_stamp(runtime, [row])}
            saved_source = {
                "id": f"private-memory:{row['id']}",
                "type": "private_memory",
                "source_key": source["key"],
                "revision": row["revision"],
                "text": source["text"],
            }
            memory_path = "/api/v1/agent/memory"
            assert (await client.post(memory_path + "/validate", json=use)).status_code == 200
            private_recall.check_sources(state.dynamics, [saved_source])
            assert (await client.post(memory_path + "/get", json={"id": row["id"]})).status_code == 200
            target = TARGET | {"root": "300", "parent": "300"}
            with pytest.raises(NativeCommentWithdrawn):
                await read_scoped_thread(
                    store, reader.read_video_thread, target, target | {"account_id": "100"}
                )
            assert len(calls) == 4
            after = memory.organized(scope, item_id=row["id"])[0]
            assert (
                after["revision"] == row["revision"]
                and after["quote"] == row["quote"]
                and after["source_withdrawn"]
            )
            assert (await client.post(memory_path + "/validate", json=use)).status_code == 409
            assert (await client.post(memory_path + "/get", json={"id": row["id"]})).status_code == 404
            with pytest.raises(ValueError, match="引用的记忆来源已变化"):
                private_recall.check_sources(state.dynamics, [saved_source])

            # Deliberately seeded *already verified* native-domain child fact;
            # this checks current grouped reference and delayed binding, not
            # a claim that a third-party child was deleted by the test server.
            root = "400"
            primary = source | {
                "key": f"thread:{BV}:{root}",
                "text": "潮水上涨的首条证据",
                "anchor": {"resource": BV, "root_id": root, "comment_id": root},
                "references": [
                    {
                        "href": f"https://www.bilibili.com/video/{BV}#reply{root}",
                        "comment_id": root,
                        "text": "潮水上涨的首条证据",
                        "author_uid": "73",
                    }
                ],
            }
            assert memory.save_organized(scope, primary, proposal, None)
            grouped = next(r for r in memory.organized(scope) if r["quote"] == primary["text"])
            secondary_href = f"https://www.bilibili.com/video/{BV}/?p=1#reply401"
            secondary = primary | {
                "text": "潮水上涨的另条证据",
                "anchor": {"resource": BV, "root_id": root, "comment_id": "401"},
                "references": [
                    {
                        "href": secondary_href,
                        "comment_id": "401",
                        "text": "潮水上涨的另条证据",
                        "author_uid": "74",
                    }
                ],
            }
            assert memory.save_organized(scope, secondary, proposal, grouped)
            grouped = memory.organized(scope, item_id=grouped["id"])[0]
            exact = {
                "id": f"private-memory:{grouped['id']}",
                "type": "private_memory",
                "source_key": secondary_href,
                "revision": grouped["revision"],
                "text": secondary["text"],
            }
            stamp = memory.organized_reference(grouped) | {"source_key": secondary_href}
            memory.validate_organized(scope, "operator", [stamp])
            private_recall.check_sources(state.dynamics, [exact])
            assert (
                await client.post(
                    memory_path + "/get", json={"id": grouped["id"], "source_key": secondary_href}
                )
            ).status_code == 200
            remember_withdrawal(store, "100", BV, root, "401")
            current = memory.organized(scope, item_id=grouped["id"])[0]
            assert current["public_memory"] and not current["source_withdrawn"]
            assert len(current["source"]["references"]) == 2
            assert (
                await client.post(
                    memory_path + "/get", json={"id": grouped["id"], "source_key": secondary_href}
                )
            ).status_code == 404
            with pytest.raises(ValueError, match="记忆来源已变更"):
                memory.validate_organized(scope, "operator", [stamp])
            with pytest.raises(ValueError, match="引用的记忆来源已变化"):
                private_recall.check_sources(state.dynamics, [exact])
            memory.validate_organized(scope, "operator", [memory.organized_reference(grouped)])

            # Real in-flight paraphrase enters the model with a valid receipt.
            # A native withdrawal before delivery must abort successful and
            # failed model completions; an unrelated provider failure alone
            # still returns the original valid receipt.
            cases = [
                ("盐晶三棱镜光谱", None, True),
                ("极地冰晶折射", httpx.ReadTimeout, True),
                ("月壤微粒复合质量", ValueError, True),
                ("蓝紫浮游植物粒度", httpx.ReadTimeout, False),
                ("青瓷釉面热膨胀", ValueError, False),
            ]
            for index, (late_marker, late_error, withdraw) in enumerate(cases):
                native_id = str(500 + index)
                model_entered.clear()
                finish_model.clear()
                memory.record_public_incident(
                    *scope[1:], incident_key=f"review-late-{native_id}",
                    highlight_date=memory.business_date(time.time()),
                    headline=late_marker, anecdote=late_marker,
                    public_sources=[{"bvid": BV, "thread_id": native_id, "comment_id": native_id,
                                     "quote": late_marker}],
                )
                request = str(uuid4())
                pending = asyncio.create_task(client.post(path, json={"request_id": request,
                                                                      "message": "帮我回忆" + late_marker}))
                try:
                    try:
                        await asyncio.wait_for(model_entered.wait(), timeout=4)
                    except TimeoutError:
                        if pending.done():
                            response = pending.result()
                            raise AssertionError(
                                f"Read completed before model slot: {response.status_code} {response.text}"
                            ) from None
                        raise
                    if withdraw:
                        target = TARGET | {"root": native_id, "parent": native_id}
                        with pytest.raises(NativeCommentWithdrawn):
                            await read_scoped_thread(
                                store, reader.read_video_thread, target, target | {"account_id": "100"}
                            )
                finally:
                    finish_model.set()
                response = await pending
                recorded = store.one("SELECT result FROM operator_chat_turns WHERE request_id=?", (request,))
                if withdraw:
                    assert response.status_code == 409 and late_marker not in response.text, response.text
                    assert recorded is None, "withdrawn reply must not become a new completed history receipt"
                else:
                    assert response.status_code == 200 and late_marker in response.json()["reply_text"], response.text
                    assert recorded and late_marker in json.loads(recorded["result"])["reply_text"]
            assert not fake.sent
    finally:
        await reader.close()
