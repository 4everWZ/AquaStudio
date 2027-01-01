"""Real TCP/SQLite/browser checks for the workbench companion's task projection."""

import asyncio
import threading
import time
from uuid import uuid4

import httpx
from playwright.sync_api import expect, sync_playwright

from tests.support.agenda_browser import run_schedule_studio
from tuber_studio.agent.tasks.runtime import TaskDecision, Tool, ToolWait
from tuber_studio.core.models import StrictModel


def test_companion_tracks_persisted_tasks_and_opens_the_exact_original(settings, monkeypatch):
    names = {"running": "核验长任务", "queued": "等待预约的任务",
             "review": "需要确认的任务", "failed": "失败任务",
             "waiting": "工具等待任务", "input": "需要补充任务", "paused": "已暂停任务", "other": "新账号任务"}
    hooks = {}
    running = threading.Event()
    identities = {name: str(uuid4()) for name in names}

    async def prepare(runtime):
        tasks = runtime.tasks
        tasks.make_plan = None
        tasks.requires_responses = lambda: False
        tasks.responses_client = lambda: None
        loop = asyncio.get_running_loop()
        gate = asyncio.Event()
        hooks["release"] = lambda: loop.call_soon_threadsafe(gate.set)
        hooks["switch"] = lambda: loop.call_soon_threadsafe(runtime.browsing.discovery.remember_account, "200")
        hooks["restore"] = lambda: loop.call_soon_threadsafe(runtime.browsing.discovery.remember_account, "100")
        runtime.browsing.discovery.remember_account("100")

        async def lookup(request, args):
            if request.goal == names["running"]:
                running.set()
                await gate.wait()
            if request.goal == names["failed"]:
                raise RuntimeError("controlled read failure")
            if request.goal == names["waiting"]:
                return ToolWait({"local_fixture_receipt": True}, 600)
            return {"confirmed": True}

        async def decide(goal, steps, tools):
            if goal == names["input"]:
                return TaskDecision(action="ask", message="请补充资料")
            if steps:
                return TaskDecision(action="finish", message="已取得回执")
            tool = "fixture_review" if goal == names["review"] else "fixture_lookup"
            return TaskDecision(action="tool", tool=tool)

        tasks.register("fixture_lookup", Tool("Isolated read", StrictModel, lookup, own_deadline=True))
        tasks.register("fixture_review", Tool("Isolated approved read", StrictModel, lookup, review=lambda _: {"review": True}))
        tasks.decide = decide

    def check(origin, token):
        with httpx.Client(base_url=origin, headers={"authorization": "Bearer " + token}, timeout=8) as api:
            def create(name, due=None):
                body = {"request_id": identities[name], "goal": names[name]}
                if due is not None:
                    body["run_at"] = due
                response = api.post("/api/v1/agent/tasks", json=body)
                response.raise_for_status()
                assert response.json()["id"] == identities[name]

            def state(name, expected):
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    row = api.get("/api/v1/agent/tasks/" + identities[name]).json()
                    if row.get("status") == expected:
                        return row
                    time.sleep(.05)
                raise AssertionError((name, row))

            create("queued", time.time() + 3600)
            create("paused", time.time() + 3600)
            api.patch("/api/v1/agent/tasks/" + identities["paused"], json={"revision": 1, "action": "pause"}).raise_for_status()
            state("paused", "paused")
            create("review")
            state("review", "awaiting_approval")
            create("input")
            state("input", "needs_input")
            create("waiting")
            state("waiting", "waiting")
            create("failed")
            state("failed", "failed")
            create("running")
            assert running.wait(8)
            state("running", "running")

            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel="msedge", args=["--disable-background-networking"])
                try:
                    context = browser.new_context(service_workers="block", viewport={"width": 1440, "height": 900})
                    def allow(route):
                        req = route.request
                        if not req.url.startswith(origin + "/"):
                            return route.abort()
                        # No external or social sends. Only read and existing acknowledgement.
                        if req.method != "GET" and not (req.method == "DELETE" and "/attention?" in req.url):
                            return route.abort()
                        headers = {**req.headers, "authorization": "Bearer " + token} if "/api/" in req.url else req.headers
                        return route.continue_(headers=headers)
                    context.route("**/*", allow)
                    context.route_web_socket("**/*", lambda _: None)
                    page = context.new_page()
                    page.goto(origin + "/#chat", wait_until="domcontentloaded")
                    card = page.get_by_test_id("companion-task-activity")
                    expect(card.locator("summary")).to_be_visible(timeout=15000)
                    assert not card.evaluate("el => el.open")
                    card.locator("summary").click()
                    for name, label in [("running", "进行中"), ("queued", "已预约"), ("review", "等待确认"),
                                        ("failed", "未完成"), ("waiting", "等待工具结果"), ("input", "等待你的答复"),
                                        ("paused", "已暂停")]:
                        expect(card.get_by_role("link", name=names[name] + " " + label)).to_be_visible(timeout=5000)
                    # The existing Pets switch also suppresses this private projection.
                    api.put("/api/v1/system/settings/performance", json={"pets_enabled": False}).raise_for_status()
                    expect(card).to_have_count(0, timeout=5000)
                    api.put("/api/v1/system/settings/performance", json={"pets_enabled": True}).raise_for_status()
                    expect(card.locator("summary")).to_be_visible(timeout=5000)
                    assert not card.evaluate("el => el.open")
                    # The same pet remains centered; the compact summary fits a narrow viewport.
                    page.set_viewport_size({"width": 390, "height": 844})
                    box = card.locator("summary").bounding_box()
                    assert box and box["x"] >= 0 and box["x"] + box["width"] <= 390
                    page.set_viewport_size({"width": 1440, "height": 900})
                    # Background work completes while the user is elsewhere. No task list reload or synthetic SSE.
                    page.goto(origin + "/#personalization", wait_until="domcontentloaded")
                    expect(card.locator("summary")).to_be_visible(timeout=15000)
                    if not card.evaluate("el => el.open"):
                        card.locator("summary").click()
                    hooks["release"]()
                    state("running", "completed")
                    finished = card.get_by_role("link", name=names["running"] + " 已完成")
                    expect(finished).to_be_visible(timeout=5000)
                    finished.click()
                    expect(page).to_have_url(origin + "/#chat/task/" + identities["running"])
                    drawer = page.locator("#chat-activity")
                    expect(drawer).to_be_visible(timeout=10000)
                    expect(drawer.get_by_role("heading", name=names["running"], exact=True)).to_be_visible(timeout=10000)
                    expect(drawer.get_by_text("已完成", exact=True)).to_be_visible(timeout=10000)
                    deadline = time.monotonic() + 5
                    while api.get("/api/v1/agent/tasks/" + identities["running"]).json()["attention"] is not None:
                        assert time.monotonic() < deadline
                        time.sleep(.05)
                    # Existing acknowledgement removes the terminal item and reload cannot replay it.
                    page.goto(origin + "/#chat", wait_until="domcontentloaded")
                    page.reload(wait_until="domcontentloaded")
                    expect(card.locator("summary")).to_be_visible(timeout=10000)
                    card.locator("summary").click()
                    expect(card.get_by_role("link", name=names["running"], exact=False)).to_have_count(0)
                    # Account change invalidates the exact action authority. Same owner may still read historical task.
                    hooks["switch"]()
                    create("other", time.time() + 3600)
                    expect(card.locator("summary")).to_have_text("任务 · 1 已预约", timeout=15000)
                    if not card.evaluate("el => el.open"):
                        card.locator("summary").click()
                    expect(card.get_by_role("link", name=names["other"] + " 已预约")).to_be_visible(timeout=15000)
                    expect(card.get_by_role("link", name=names["review"], exact=False)).to_have_count(0)
                    assert api.get("/api/v1/agent/tasks/" + identities["running"]).json()["status"] == "completed"
                    hooks["restore"]()
                    page.reload(wait_until="domcontentloaded")
                    expect(card).to_have_count(0, timeout=15000)
                finally:
                    browser.close()

    run_schedule_studio(settings, monkeypatch, check, prepare=prepare)
