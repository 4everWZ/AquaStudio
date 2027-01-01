"""Actual shared upload control, browser decode and bidirectional draft readback."""
import asyncio
import json
import sys
import time
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from tests.support.agenda_browser import run_browser_studio
from tests.support.dynamic_originals import draft, picture
from tests.support.fake_bilibili import ControlledPlatform
from tuber_studio.persona.assets.meme_inspection import ImageInspector


def browse(origin, token, index):
    first, second = picture(), picture("JPEG", "green")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge", args=["--disable-background-networking"])
        context = browser.new_context(service_workers="block")
        context.route("**/*", lambda route: route.continue_()
                      if route.request.url.startswith(origin + "/") else route.abort())
        try:
            page = context.new_page()
            page.goto(origin + "/#chat")
            page.locator("#token").fill(token)
            page.locator("#login-form button").click()
            chat = page.locator("[data-dynamic-original-image]")
            expect(chat).to_be_visible(timeout=30000)
            field = page.locator("[data-dynamic-original-file]")
            with page.expect_response(lambda response: response.url.endswith("/original-image")) as saved:
                field.set_input_files({"name":"original.png","mimeType":"image/png","buffer":first})
            assert saved.value.ok, saved.value.text()
            ref = saved.value.json()["illustration"]
            preview = page.get_by_role("img", name="随正文发布的动态配图")
            expect(preview).to_be_visible()
            preview.evaluate("async i => { await i.decode(); }")
            assert preview.evaluate("i => [i.naturalWidth,i.naturalHeight]") == [120,140]
            assert context.request.get(origin + preview.get_attribute("src")).body() == first

            # Navigate using the chat card, then replace the same draft from the actual workbench.
            page.get_by_role("link", name="打开动态工作台").click()
            row = page.locator(f"[data-post-id='{index[0]}']")
            expect(row).to_be_visible()
            row.click()
            shown = page.locator("[data-dynamic-illustration] img")
            expect(shown).to_be_visible()
            assert ref["artifact_id"] in shown.get_attribute("src")
            with page.expect_response(lambda response: response.url.endswith("/original-image")) as replaced:
                page.locator("[data-dynamic-original-file]").set_input_files(
                    {"name":"second.jpg","mimeType":"image/jpeg","buffer":second},
                )
            assert replaced.value.ok, replaced.value.text()
            ref2 = replaced.value.json()["illustration"]
            expect(shown).to_have_attribute("src", f"/api/v1/operations/illustrations/dynamics/{index[0]}/{ref2['artifact_id']}")
            shown.evaluate("async i => { await i.decode(); }")
            assert context.request.get(origin + shown.get_attribute("src")).body() == second
            page.goto(origin + "/#chat")
            expect(preview).to_be_visible()
            expect(preview).to_have_attribute("src", f"/api/v1/operations/illustrations/dynamics/{index[0]}/{ref2['artifact_id']}")
            assert context.request.get(origin + preview.get_attribute("src")).body() == second
            assert context.request.get(origin + f"/api/v1/operations/illustrations/dynamics/{index[0]}/{ref['artifact_id']}").status == 404
        finally:
            browser.close()


def test_chat_upload_workbench_replace_and_reopen(settings, monkeypatch):
    adapter = ControlledPlatform()
    index = []
    initial_count = []
    async def prepare(rt):
        monkeypatch.setattr(rt.account, "display_account_id", lambda: "100")
        rt.browsing.discovery.remember_account("100")
        rt.store.set("illustration_policy", {"generate_images":False,"use_memes":False})
        post_id = draft(rt)
        index.append(post_id)
        initial_count.append(rt.store.one("SELECT COUNT(*) AS n FROM meme_assets")["n"])
        char = rt.character
        saved = {"account_id":"100","reply_text":"已准备图文草稿。",
                 "card":{"type":"dynamic_draft","data":{"id":post_id}}}
        rt.store.execute("INSERT INTO operator_chat_turns VALUES(?,?,?,?,?,?)",
                         (str(uuid4()),char["id"],char["version"],"准备今天的动态",json.dumps(saved),time.time()))
        if sys.platform == "win32":
            # Browser harness uses SelectorEventLoop to avoid Edge disconnect stalls. Native
            # ffprobe requires Proactor subprocess support, so execute the unchanged decoder there.
            async def inspect(content):
                return await asyncio.to_thread(lambda: asyncio.run(ImageInspector().inspect(content)))
            monkeypatch.setattr(rt.operation_images.originals, "inspect", inspect)
    def verify(rt):
        assert rt.store.one("SELECT COUNT(*) AS n FROM meme_assets")["n"] == initial_count[0]
        assert not adapter.sent
    run_browser_studio(settings, monkeypatch, adapter, browse, index, prepare=prepare, verify=verify)
