"""A second foreground turn and private draft recovery in the real workbench."""

import asyncio
import threading

from playwright.sync_api import expect, sync_playwright

from tests.support.agenda_browser import run_schedule_studio
from tests.support.chat_handoff import DRAFT_REQUEST, ORIGINAL_REQUEST, REFERENCE, install_draft_editor


def test_owner_can_chat_while_original_comment_draft_runs(settings, monkeypatch):
    ready = threading.Event()
    hooks = {}

    async def prepare(runtime):
        working, release, _ = install_draft_editor(runtime, monkeypatch)
        loop = asyncio.get_running_loop()
        hooks["release"] = lambda: loop.call_soon_threadsafe(release.set)

        async def witness():
            await working.wait()
            ready.set()

        hooks["witness"] = asyncio.create_task(witness())

    def check(origin, token):
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge", args=["--disable-background-networking"])
            try:
                context = browser.new_context(service_workers="block")
                received = []

                def gate(route):
                    request = route.request
                    if not request.url.startswith(origin + "/"):
                        return route.abort()
                    if request.method == "POST" and request.url.endswith("/api/v1/agent/chat/stream"):
                        received.append(request.post_data_json["message"])
                    elif request.method != "GET":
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
                    expect(submit).to_have_attribute("aria-label", "发送")
                    submit.click()

                say(ORIGINAL_REQUEST)
                expect(page.get_by_text("录到了鲸鱼叫声", exact=False).first).to_be_visible()
                expect(page.locator('a[href*="#reply12"]').first).to_be_attached()
                say(DRAFT_REQUEST)
                expect(page.get_by_text("可以继续聊天，结果会回到这里").first).to_be_visible()
                assert ready.wait(timeout=8), "private editor has not started"
                say("先聊点别的吧")
                expect(page.get_by_text("今天聊海边吧。", exact=True)).to_be_visible()
                hooks["release"]()
                draft = page.locator("[data-request-id]").filter(has_text="你录到的鲸鱼叫声很有意思")
                expect(draft.first).to_be_visible(timeout=15000)
                expect(draft.first.locator('a[href*="#reply12"]').first).to_be_visible()
                expect(draft.first.locator(f'a[href="{REFERENCE}"]')).to_be_visible()
                page.reload(wait_until="domcontentloaded")
                expect(draft.first).to_be_visible()
                expect(draft.first.locator('a[href*="#reply12"]').first).to_be_visible()
                assert received == [ORIGINAL_REQUEST, DRAFT_REQUEST, "先聊点别的吧"]
            finally:
                hooks["release"]()
                browser.close()

    run_schedule_studio(settings, monkeypatch, check, prepare=prepare)
