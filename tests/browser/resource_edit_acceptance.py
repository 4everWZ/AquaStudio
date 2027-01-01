"""Real browser round trip for owner-reviewed resource changes, with no platform writes."""

from playwright.sync_api import expect, sync_playwright

from tests.support.agenda_browser import run_browser_studio
from tests.support.fake_bilibili import ControlledPlatform


def roundtrip(origin, token):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge", args=["--disable-background-networking"])
        try:
            context = browser.new_context(viewport={"width": 1440, "height": 1000})
            context.route("**/*", lambda route: (
                route.continue_() if route.request.url.startswith(origin + "/") else route.abort()
            ))
            chat = context.new_page()
            chat.goto(origin)
            chat.locator("#token").fill(token)
            chat.locator("#login-form button").click()
            chat.locator("#operator-chat-input").wait_for()

            editor = context.new_page()
            editor.goto(origin + "/#characters")
            editor.set_default_timeout(15000)
            chat.set_default_timeout(15000)
            background = editor.locator("#oc-background")
            style = editor.locator("#oc-speaking-style")
            expect(style).to_be_enabled()
            original_style = style.input_value()
            original_background = background.input_value()

            def send(text):
                previous_count = chat.locator(".operator-chat-card [data-resource-proposal]").count()
                chat.locator("#operator-chat-input").fill(text)
                chat.locator("#operator-chat-send").click()
                cards = chat.locator(".operator-chat-card [data-resource-proposal]")
                expect(cards).to_have_count(previous_count + 1)
                return cards.last

            # Keep a local draft while confirming a change in another editor.
            background.fill("尚未保存的本地背景")
            order = "请帮我把角色卡的说话风格改为「一句话讲清一件事」"
            card = send(order)
            expect(card).to_contain_text("待确认")
            expect(style).to_have_value(original_style)
            card.get_by_role("button", name="确认执行修改", exact=True).click()
            expect(card).to_contain_text("已执行")
            expect(editor.get_by_role("alert").filter(has_text="本地草稿仍保留")).to_be_visible()
            expect(background).to_have_value("尚未保存的本地背景")
            editor.once("dialog", lambda dialog: dialog.accept())
            editor.locator("#reset-character").click()
            expect(style).to_have_value("一句话讲清一件事")
            expect(background).to_have_value(original_background)

            # Reverse the direction: design and confirm in workbench, undo in Chat.
            editor.get_by_text("自主设计与修订历史", exact=False).click()
            editor.get_by_label("设计目标").fill("测试背景设计")
            editor.get_by_role("checkbox", name="角色背景", exact=True).check()
            editor.get_by_label("临时生效分钟数").fill("5")
            editor.get_by_role("button", name="授权设计并预览", exact=True).click()
            panel = editor.locator("[data-resource-proposal]")
            expect(panel).to_contain_text("新背景：海边书房")
            expect(background).to_have_value(original_background)
            panel.get_by_role("button", name="确认执行修改", exact=True).click()
            expect(panel).to_contain_text("已执行")
            expect(background).to_have_value("新背景：海边书房")
            expect(editor.get_by_text("临时覆盖有效至", exact=False)).to_be_visible()
            panel.get_by_label("效果反馈").fill("这次背景更加具体")
            panel.get_by_role("button", name="记录反馈", exact=True).click()
            expect(panel).to_contain_text("这次背景更加具体")
            undo = send("撤销上次角色卡修改")
            expect(undo).to_contain_text("待确认")
            undo.get_by_role("button", name="确认执行修改", exact=True).click()
            expect(undo).to_contain_text("已执行")
            expect(background).to_have_value(original_background)
            expect(style).to_have_value("一句话讲清一件事")

            # A suggestion and a cancelled proposal never alter the editor.
            with editor.expect_response(lambda response: response.url.endswith("/design")) as suggestion_response:
                editor.get_by_role("button", name="仅生成设计建议", exact=True).click()
            assert suggestion_response.value.ok, suggestion_response.value.text()
            expect(panel).to_contain_text("设计建议")
            expect(panel.get_by_role("button", name="确认执行修改", exact=True)).to_have_count(0)
            expect(background).to_have_value(original_background)
            cancelled = send("把角色卡的说话风格改为「无需执行的预览」")
            cancelled.get_by_role("button", name="取消修改", exact=True).click()
            expect(cancelled).to_contain_text("已取消")
            expect(style).to_have_value("一句话讲清一件事")

            # Manual save invalidates an older pending proposal and refreshes history.
            conflict = send("把角色卡的说话风格改为「旧版本预览」")
            style.fill("号主手工修改")
            editor.locator("#save-character").click()
            expect(editor.get_by_text("角色已保存。", exact=True)).to_be_visible()
            expect(conflict).to_contain_text("版本冲突", timeout=15000)
            expect(conflict.get_by_role("button", name="确认执行修改", exact=True)).to_have_count(0)
            expect(style).to_have_value("号主手工修改")
            editor.reload()
            expect(style).to_have_value("号主手工修改")
        finally:
            browser.close()


def test_resource_edit_browser(settings, monkeypatch):
    adapter = ControlledPlatform()

    async def design(_runtime, _instruction, _data, model, **_options):
        return model(rationale="补充居住环境", edits=[{"path": "core.background", "value": "新背景：海边书房"}])

    monkeypatch.setattr("tuber_studio.app.routes.resources.generate_owner_command", design)

    def verify(runtime):
        assert runtime.character["speaking_style"] == "号主手工修改"
        assert not adapter.sent

    run_browser_studio(settings, monkeypatch, adapter, roundtrip, verify=verify)


def home_roundtrip(origin, token):
    """Use the actual anchored owner command, resource receipt and existing home editor."""
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge", args=["--disable-background-networking"])
        try:
            context = browser.new_context(viewport={"width": 1440, "height": 1000})
            context.route("**/*", lambda route: (
                route.continue_() if route.request.url.startswith(origin + "/") else route.abort()
            ))
            page = context.new_page()
            page.goto(origin)
            page.locator("#token").fill(token)
            page.locator("#login-form button").click()
            page.locator("#operator-chat-input").wait_for()
            page.set_default_timeout(15000)
            panel = page.get_by_role("region", name="互动家园", exact=True)
            slot = panel.get_by_label("摆放位置")
            cards = page.locator(".operator-chat-card [data-resource-proposal]")
            card_count = 0

            def open_home():
                page.goto(origin + "/#personalization")
                opener = panel.get_by_role("button", name="互动家园", exact=True)
                expect(opener).to_be_visible()
                if opener.get_attribute("aria-expanded") != "true":
                    opener.click()
                expect(panel.locator("canvas")).to_have_attribute("data-lens", "wide")

            def send(text):
                nonlocal card_count
                page.goto(origin + "/#chat")
                page.locator("#operator-chat-input").wait_for()
                expect(cards).to_have_count(card_count)
                page.locator("#operator-chat-input").fill(text)
                page.locator("#operator-chat-send").click()
                card_count += 1
                expect(cards).to_have_count(card_count)
                card = cards.last
                expect(card).to_contain_text("待确认")
                return card

            def confirm(card):
                card.get_by_role("button", name="确认执行修改", exact=True).click()
                expect(card).to_contain_text("已执行")
                open_home()

            def room():
                response = context.request.get(origin + "/api/v1/persona/home")
                assert response.ok
                return response.json()

            open_home()
            expect(slot).to_have_value("window")
            move = send("请把家园布置的琥珀台灯改成「床头柜」")
            expect(move).to_contain_text("床头柜")
            assert room()["revision"] == 0
            confirm(move)
            expect(slot).to_have_value("bedside")
            expect(panel).to_contain_text("已固定")
            assert room()["revision"] == 1
            page.reload()
            open_home()
            expect(slot).to_have_value("bedside")

            undo = send("撤销上次家园布置修改")
            confirm(undo)
            expect(slot).to_have_value("window")
            assert room()["revision"] == 2
            assert room()["items"][0]["locked_until"] is None

            # Reverse direction: ordinary editor writes the same resource revision.
            slot.select_option("bedside")
            panel.get_by_role("button", name="保存布置", exact=True).click()
            expect(panel).to_contain_text("第 3 版")
            back = send("请把家园布置的琥珀台灯改成「窗台」")
            expect(back).to_contain_text("床头柜")
            expect(back).to_contain_text("窗台")
            confirm(back)
            expect(slot).to_have_value("window")
            assert room()["revision"] == 4
            panel.get_by_role("button", name="撤销上次布置", exact=True).click()
            expect(slot).to_have_value("bedside")
            final = room()
            assert final["revision"] == 5 and final["items"][0]["locked_until"] is None
            assert all(not item["grants"] for item in final["items"])
        finally:
            browser.close()

def test_home_resource_browser(settings, monkeypatch):
    from fastapi.testclient import TestClient

    from tuber_studio.app import create_app

    adapter = ControlledPlatform()

    async def prepare(runtime):
        await runtime.heartbeat.close()

    def verify(runtime):
        lamp = runtime.home.view().items[0]
        assert lamp.slot == "bedside" and lamp.locked_until is None
        assert not adapter.sent

    run_browser_studio(settings, monkeypatch, adapter, home_roundtrip, verify=verify, prepare=prepare)
    with TestClient(create_app(settings, adapter=adapter)) as client:
        client.post("/api/v1/system/auth/login", json={"token": settings.admin_token}).raise_for_status()
        room = client.get("/api/v1/persona/home").raise_for_status().json()
        assert room["revision"] == 5 and room["items"][0]["slot"] == "bedside"
        assert not room["items"][0]["grants"] and not adapter.sent