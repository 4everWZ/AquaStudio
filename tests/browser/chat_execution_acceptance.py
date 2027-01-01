"""Actual workbench browser acceptance: independent chat, reload, anchored Reply and cancellation."""

import asyncio
import threading

from fastapi import HTTPException
from playwright.sync_api import expect, sync_playwright

from tests.support.agenda_browser import run_schedule_studio
from tuber_studio.agent.chat import router as turn_router
from tuber_studio.agent.chat.models import ChatIntent


def test_real_chat_accepts_new_message_and_recovers_each_execution(settings, monkeypatch):
    hooks = {}
    submitted = {}
    captures = {}
    retry_attempts = []
    gates = {name: threading.Event() for name in ("A", "D", "E")}

    async def prepare(runtime):
        loop = asyncio.get_running_loop()
        release = {name: asyncio.Event() for name in gates}
        hooks.update({name: lambda event=event: loop.call_soon_threadsafe(event.set) for name, event in release.items()})

        async def route(ctx, char, account, request_id, data, *args, **kwargs):
            submitted[data.message] = request_id
            captures[data.message] = kwargs.get("history", [])
            if data.message == "故障后继续":
                retry_attempts.append((request_id, data.reply_to_message_id))
                if len(retry_attempts) == 1:
                    raise HTTPException(503, "controlled temporary failure")
            if data.message in release:
                gates[data.message].set()
                await release[data.message].wait()
            result = ChatIntent(action="chat")
            result._identity_reply = True
            result._reply_markdown = "原始两项：鲸鱼、海豹" if data.message == "A" else data.message + " answered"
            return result

        monkeypatch.setattr(turn_router, "route_chat_turn", route)

    def check(origin, token):
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge", args=["--disable-background-networking"])
            try:
                context = browser.new_context(service_workers="block")

                def gate(route):
                    request = route.request
                    if not request.url.startswith(origin + "/"):
                        return route.abort()
                    if request.method != "GET" and not (
                        request.method == "POST" and (request.url.endswith("/api/v1/agent/chat/stream")
                                                       or request.url.endswith("/stop-generation"))
                    ):
                        return route.abort()
                    if "/api/" in request.url:
                        return route.continue_(headers={**request.headers, "authorization": "Bearer " + token})
                    return route.continue_()

                context.route("**/*", gate)
                context.route_web_socket("**/*", lambda _: None)
                page = context.new_page()
                page.goto(origin + "/#chat", wait_until="domcontentloaded")
                box = page.locator("#operator-chat-input")
                submit = page.locator("#operator-chat-send")

                def say(text):
                    box.fill(text)
                    expect(submit).to_be_enabled()
                    submit.click()

                def row(text):
                    return page.locator("[data-request-id]").filter(has=page.locator(".operator-chat-user", has_text=text)).first

                say("A")
                assert gates["A"].wait(4)
                expect(row("A").get_by_text("停止生成")).to_be_visible()
                say("B")
                expect(page.get_by_text("B answered", exact=True)).to_be_visible()
                # Reload while A's network stream is still in progress; the server keeps executing.
                page.reload(wait_until="domcontentloaded")
                expect(page.get_by_text("B answered", exact=True)).to_be_visible()
                expect(row("A").get_by_text("停止生成")).to_be_visible()
                hooks["A"]()
                expect(page.get_by_text("原始两项：鲸鱼、海豹", exact=True)).to_be_visible(timeout=15000)
                actual = page.locator("#operator-chat-feed [data-request-id]").evaluate_all("(rows) => rows.map(row => row.dataset.requestId)")
                assert actual[:2] == [submitted["A"], submitted["B"]]
                row("A").get_by_role("button", name="回复这条答复").click()
                expect(page.get_by_text("回复：原始两项：鲸鱼、海豹")).to_be_visible()
                say("展开第二项")
                expect(page.get_by_text("展开第二项 answered", exact=True)).to_be_visible()
                assert captures["展开第二项"] == [
                    {"role": "user", "content": "A"},
                    {"role": "assistant", "content": "原始两项：鲸鱼、海豹"},
                ]
                row("展开第二项").get_by_role("button", name="查看话题").click()
                topic = page.get_by_role("dialog", name="话题脉络")
                expect(topic.get_by_text("展开第二项 answered", exact=True)).to_be_visible()
                expect(topic.get_by_text("B answered", exact=True)).to_have_count(0)
                topic.get_by_role("button", name="返回主线").click()
                expect(topic).to_have_count(0)
                row("展开第二项").get_by_title("定位原消息").click()
                expect(row("A").locator(".operator-chat-reply")).to_be_focused()
                row("展开第二项").get_by_role("button", name="查看话题").click()
                topic.get_by_role("button", name="从这里继续").last.click()
                expect(page.get_by_text("回复：展开第二项 answered")).to_be_visible()
                say("继续第二项")
                expect(page.get_by_text("继续第二项 answered", exact=True)).to_be_visible()
                assert [item["content"] for item in captures["继续第二项"]] == [
                    "A", "原始两项：鲸鱼、海豹", "展开第二项", "展开第二项 answered",
                ]
                row("A").get_by_role("button", name="回复这条答复").click()
                say("故障后继续")
                expect(row("故障后继续").get_by_role("button", name="重试这条消息")).to_be_visible()
                page.reload(wait_until="domcontentloaded")
                failed = row("故障后继续")
                expect(failed.get_by_role("button", name="重试这条消息")).to_be_visible()
                expect(failed.get_by_text("原始两项：鲸鱼、海豹", exact=True)).to_be_visible()
                failed.get_by_role("button", name="重试这条消息").click()
                expect(page.get_by_text("故障后继续 answered", exact=True)).to_be_visible()
                assert retry_attempts == [(retry_attempts[0][0], "assistant:"+submitted["A"])]*2
                say("D")
                assert gates["D"].wait(4)
                say("E")
                assert gates["E"].wait(4)
                row("D").get_by_role("button", name="停止生成").click()
                expect(row("D").get_by_text("已取消这条回复。")).to_be_visible()
                expect(row("E").get_by_role("button", name="停止生成")).to_be_visible()
                hooks["E"]()
                expect(page.get_by_text("E answered", exact=True)).to_be_visible()
                assert submitted["D"] != submitted["E"]
            finally:
                for release in hooks.values():
                    release()
                browser.close()

    run_schedule_studio(settings, monkeypatch, check, prepare=prepare)

def test_real_activity_selects_and_restores_a_private_event_edition(settings, monkeypatch):
    from uuid import uuid4

    root, prior = str(uuid4()), str(uuid4())
    title = "条件到后私下比较旧成果"
    ref = {"task_id": prior, "task_revision": 1, "edition": 1}

    async def prepare(runtime):
        await runtime.heartbeat.close()
        await runtime.tasks.close()
        runtime.browsing.discovery.remember_account("100")
        tasks = runtime.tasks
        goal = tasks.create(root, title)
        tasks.workspace.promote(goal)
        tasks._save(goal, status="cancelled")
        past = tasks.create(prior, "独立旧方案")
        with runtime.store.db as db:
            tasks.workspace.record_delivery(db, past, "原版：12秒。")
        tasks.workspace.edit(past, 1, 1, "新版：不是本次比较材料。")
        tasks._save(past, status="cancelled")

    def check(origin, token):
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge", args=["--disable-background-networking"])
            try:
                context = browser.new_context(service_workers="block")

                def gate(route):
                    request = route.request
                    if not request.url.startswith(origin + "/"):
                        return route.abort()
                    if request.method != "GET" and not (
                        request.method in {"PUT", "DELETE"}
                        and f"/api/v1/agent/tasks/{root}/goal/" in request.url
                    ):
                        return route.abort()
                    if "/api/" in request.url:
                        return route.continue_(headers={**request.headers, "authorization": "Bearer " + token})
                    return route.continue_()

                context.route("**/*", gate)
                context.route_web_socket("**/*", lambda _: None)
                page = context.new_page()

                def open_activity():
                    page.goto(origin + "/#chat")
                    page.reload(wait_until="domcontentloaded")
                    toggle = page.locator("#chat-activity-toggle")
                    expect(toggle).to_be_visible()
                    panel = page.locator("#chat-activity-content")
                    if not panel.is_visible():
                        toggle.click()
                    expect(panel).to_be_visible()
                    back = panel.get_by_role("button", name="全部活动")
                    if back.is_visible():
                        back.click()
                    panel.get_by_role("button", name=title, exact=False).first.click()
                    return panel

                for kind in ("comment", "inbox"):
                    panel = open_activity()
                    panel.get_by_role("button", name="评论事件跟踪" if kind == "comment" else "来信事件跟踪").click()
                    if kind == "comment":
                        panel.get_by_label("视频 BV 号或动态目标").fill("dynamic:123")
                        panel.get_by_label("评论根 ID").fill("55")
                        panel.get_by_label("条件满足后交办的私有文本工作（可选）").fill("和原版对比")
                        name, route = "授权跟踪此评论楼", "comment-events"
                    else:
                        panel.get_by_label("发送者 UID").fill("200")
                        panel.get_by_label("来信后交办的私有文本工作（可选）").fill("和原版对比")
                        name, route = "授权跟踪此 UID", "events"
                    panel.get_by_role("button", name="选择既有成果").click()
                    panel.get_by_label("既有任务（选近期任务或填写任务 ID）").fill(prior)
                    panel.get_by_role("button", name="读取成果版本").click()
                    panel.get_by_role("button", name="使用 r1 v1", exact=False).click()
                    expect(panel.get_by_text("r1 v1", exact=False)).to_be_visible()
                    with page.expect_response(lambda res: res.request.method == "PUT" and res.url.endswith("/goal/" + route)) as saved:
                        panel.get_by_role("button", name=name).click()
                    assert saved.value.status == 200 and saved.value.json()["prior_artifact"] == ref
                    expect(panel.get_by_text("已授权本次工作", exact=False)).to_be_visible()
                    panel = open_activity()
                    panel.get_by_role("button", name="评论事件跟踪" if kind == "comment" else "来信事件跟踪").click()
                    expect(panel.get_by_text("r1 v1", exact=False)).to_be_visible()
                    expect(panel.get_by_text("已授权本次工作", exact=False)).to_be_visible()
                    if kind == "comment":
                        panel.get_by_role("button", name="取消关联").click()
                        with page.expect_response(lambda res: res.request.method == "PUT" and res.url.endswith("/goal/comment-events")) as cleared:
                            panel.get_by_role("button", name=name).click()
                        assert cleared.value.status == 200 and cleared.value.json()["prior_artifact"] is None
            finally:
                browser.close()

    def verify(runtime):
        events = runtime.tasks.goal_events
        assert events.get(root)["prior_artifact"] == ref
        assert events.comments.get(root)["prior_artifact"] is None
        assert not runtime.store.all("SELECT * FROM account_writes")
        assert not runtime.store.all("SELECT * FROM dm_attempts")
        assert len(runtime.tasks.workspace.runs(root)) == 1

    run_schedule_studio(settings, monkeypatch, check, prepare=prepare, verify=verify)
