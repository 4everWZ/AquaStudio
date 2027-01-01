"""Offline, repeatable workbench measurements. Run explicitly with pytest -s."""

import asyncio
import json
import statistics
import threading
import time
import tracemalloc

from playwright.sync_api import expect, sync_playwright

from tests.support.agenda_browser import run_schedule_studio
from tests.support.agent_helpers import studio as studio
from tests.support.agent_helpers import turn
from tuber_studio.agent.chat import router as turn_router
from tuber_studio.agent.chat.models import ChatIntent


async def test_main_history_projection(studio, monkeypatch):
    runtime, client = studio
    contexts = []

    async def route(ctx, *args, **kwargs):
        contexts.append(ctx)
        return ChatIntent(action="chat")

    async def generate(messages, **kwargs):
        return "这是同一个长度的示例回答，回读时应该只留下必要的主线记录。"

    monkeypatch.setattr(turn_router, "route_chat_turn", route)
    monkeypatch.setattr(runtime.chat_llm, "generate_text_stream", generate, raising=False)
    for index in range(3):
        root = await turn(client, f"准备第{index}个视频的安排")
        for number in range(3):
            await turn(client, f"请提供第{number}套独立方案", reply_to_message_id=root["assistant_message_id"])

    def project():
        ctx = contexts[0]
        return ctx.assistant_history(runtime.character, ctx.account(), full_turns=True)

    samples = []
    for _ in range(42):
        started = time.perf_counter()
        project()
        samples.append((time.perf_counter() - started) * 1000)
    tracemalloc.start()
    try:
        wire = project()
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert all(any(item["content"] == f"准备第{i}个视频的安排" for item in wire) for i in range(3))
    print(json.dumps({
        "history_messages": len(wire),
        "history_json_bytes": len(json.dumps(wire, ensure_ascii=False).encode()),
        "projection_ms_median": round(statistics.median(samples[2:]), 3),
        "projection_peak_bytes": peak,
    }))


def test_chat_interaction_timings(settings, monkeypatch):
    entered = threading.Event()
    release = []
    samples = {"input_ready_ms": [], "parallel_reply_ms": [], "resume_ms": []}

    async def prepare(runtime):
        loop = asyncio.get_running_loop()
        wait = asyncio.Event()
        release.append(lambda: loop.call_soon_threadsafe(wait.set))

        async def route(ctx, char, account, request_id, data, *args, **kwargs):
            if data.message.startswith("A"):
                wait.clear()
                entered.set()
                await wait.wait()
            result = ChatIntent(action="chat")
            result._identity_reply = True
            result._reply_markdown = data.message + " answered"
            return result

        monkeypatch.setattr(turn_router, "route_chat_turn", route)

    def check(origin, token):
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge", args=["--disable-background-networking"])
            try:
                for index in range(5):
                    context = browser.new_context(service_workers="block")

                    def gate(route):
                        request = route.request
                        if not request.url.startswith(origin + "/"):
                            return route.abort()
                        if request.method != "GET" and not (
                            request.method == "POST" and request.url.endswith("/api/v1/agent/chat/stream")
                        ):
                            return route.abort()
                        if "/api/" in request.url:
                            return route.continue_(headers={**request.headers, "authorization": "Bearer " + token})
                        return route.continue_()

                    context.route("**/*", gate)
                    context.route_web_socket("**/*", lambda _: None)
                    page = context.new_page()
                    page.add_init_script("""
                        window.timings = {};
                        document.addEventListener("click", (event) => {
                            if (event.target.closest("#operator-chat-send")) window.timings.sent = performance.now();
                        }, true);
                        new MutationObserver(() => {
                            const ready = document.querySelector("#operator-chat-input:not(:disabled)");
                            if (ready && ready.getClientRects().length) window.timings.input ??= performance.now();
                            for (const node of document.querySelectorAll(".operator-chat-reply")) {
                                if (node.getClientRects().length) window.timings[node.textContent.trim()] ??= performance.now();
                            }
                        }).observe(document, {childList: true, attributes: true, characterData: true, subtree: true});
                    """)
                    page.goto(origin + "/#chat", wait_until="domcontentloaded")

                    def submit(text):
                        page.locator("#operator-chat-input").fill(text)
                        page.locator("#operator-chat-send").click()

                    slow, quick = f"A{index}", f"B{index}"
                    entered.clear()
                    submit(slow)
                    assert entered.wait(4)
                    submit(quick)
                    expect(page.get_by_text(quick + " answered", exact=True)).to_be_visible()
                    expect(page.get_by_text(slow + " answered", exact=True)).to_have_count(0)
                    resumed = page.evaluate("performance.now()")
                    release[0]()
                    expect(page.get_by_text(slow + " answered", exact=True)).to_be_visible()
                    metrics = page.evaluate("window.timings")
                    samples["input_ready_ms"].append(metrics["input"])
                    samples["parallel_reply_ms"].append(metrics[quick + " answered"] - metrics["sent"])
                    samples["resume_ms"].append(metrics[slow + " answered"] - resumed)
                    context.close()
            finally:
                release[0]()
                browser.close()

    run_schedule_studio(settings, monkeypatch, check, prepare=prepare)
    print(json.dumps({key: [round(x, 2) for x in values] for key, values in samples.items()}))
