"""Verify private Studio picture delivery in the built UI over a real local HTTP socket."""
from io import BytesIO

from PIL import Image
from playwright.sync_api import expect, sync_playwright

from tests.support.agenda_browser import run_browser_studio
from tests.support.fake_bilibili import ControlledPlatform
from tests.support.pictures import LocalComposition


def open_picture(origin, token, tmp_path):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge", args=["--disable-background-networking"])
        try:
            session = browser.new_context(service_workers="block", accept_downloads=True)
            session.route("**/*", lambda route: route.continue_()
                          if route.request.url.startswith(origin + "/") else route.abort())
            page = session.new_page()
            page.goto(origin + "/#chat")
            page.locator("#token").fill(token)
            page.locator("#login-form button").click()
            page.locator("#operator-chat-input").fill("/画 月下在海边一起喝茶。")
            page.locator("#operator-chat-send").click()
            image = page.get_by_role("img", name="为这段对话新画的作品", exact=False)
            expect(image).to_be_visible(timeout=30000)
            expect(page.get_by_text("程序绘图", exact=False)).to_be_visible()
            image.evaluate("async i => { await i.decode(); }")
            assert image.evaluate("i => [i.naturalWidth, i.naturalHeight]") == [640, 512]
            url = image.get_attribute("src")
            with page.expect_download() as event:
                page.get_by_role("link", name="保存原图").click()
            dest = tmp_path / "original.png"
            event.value.save_as(dest)
            data = session.request.get(origin + url)
            assert data.ok and data.body() == dest.read_bytes()
            with Image.open(BytesIO(data.body())) as decoded:
                assert decoded.format == "PNG" and decoded.size == (640, 512)
                # The direct canvas represents the stated moonlit scene, both companions,
                # and the cup. These sample interiors are away from antialiased edges.
                pixels = decoded.convert("RGB")
                assert pixels.getpixel((20, 20)) == (32, 57, 82)  # night sky
                assert pixels.getpixel((539, 66)) == (246, 223, 181)  # moon
                assert pixels.getpixel((237, 330)) == (145, 193, 208)  # whale companion
                assert pixels.getpixel((410, 333)) == (69, 91, 117)  # human companion
                assert pixels.getpixel((352, 356)) == (101, 155, 203)  # mug
            page.reload()
            expect(image).to_be_visible()
            image.evaluate("async i => { await i.decode(); }")
        finally:
            browser.close()


def test_draw_decode_download_and_reopen(settings, monkeypatch, tmp_path):
    adapter = ControlledPlatform()
    composer = LocalComposition()

    async def prepare(rt):
        monkeypatch.setattr(rt.operation_llm, "config", composer.config, raising=False)
        monkeypatch.setattr(rt.operation_llm, "generate_json", composer.generate_json, raising=False)

    run_browser_studio(settings, monkeypatch, adapter, open_picture, tmp_path, prepare=prepare)
    assert not composer.requests and not adapter.sent
