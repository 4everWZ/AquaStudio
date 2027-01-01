"""Real private-board UI, isolated SQLite and localhost fake platform; no provider traffic."""

import os
from pathlib import Path
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from tests.support.agenda_browser import run_browser_studio
from tests.support.fake_comment_assignment import Channel, bind_studio
from tuber_studio.app import factory

BASE = "/api/v1/operations/social/teahouse"


def check_board(origin, token):
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", args=["--disable-background-networking"])
        try:
            c = browser.new_context(viewport={"width": 1100, "height": 860})
            c.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
            assert c.request.get(origin + BASE).status in (401, 403)
            page = c.new_page()
            page.set_default_timeout(12000)
            page.goto(origin)
            page.locator("#token").fill(token)
            page.locator("#login-form button").click()
            page.locator("#operator-chat-input").wait_for()
            page.evaluate("location.hash='social/teahouse'")
            board = page.get_by_role("region", name="工坊茶水间", exact=True)
            expect(board).to_contain_text("板上还很安静")
            expect(board).to_contain_text("已暂停")
            page.locator("summary").filter(has_text="参与设置").click()
            board.get_by_label("当前角色").select_option("read")
            author = board.get_by_label("号主的话题或续帖")
            author.fill("这一期的片尾停在哪个鼓点？")
            board.get_by_role("button", name="以号主身份贴上").click()
            thread = board.get_by_role("button", name="这一期的片尾停在哪个鼓点？", exact=False)
            expect(thread).to_contain_text("等第一声回应")
            thread.click()
            expect(board.get_by_role("listitem")).to_contain_text("#1")
            board.get_by_role("button", name="书签", exact=True).click()
            expect(thread).to_contain_text("书签到 #1")
            board.get_by_label("续当前话题").check()
            author.fill("最后半拍停一下。")
            board.get_by_role("button", name="以号主身份贴上").click()
            expect(board.get_by_role("listitem")).to_have_count(2)
            expect(board.get_by_role("listitem").last).to_contain_text("回复 #1")
            page.once("dialog", lambda d: d.accept())
            board.get_by_role("listitem").last.get_by_role("button", name="撤回").click()
            expect(board.get_by_role("listitem").last).to_contain_text("［已撤回］")
            expect(board).not_to_contain_text("最后半拍停一下。")
            board.get_by_role("button", name="观察日记").click()
            expect(board).to_contain_text("还没有实际发表的楼层")
            page.reload()
            expect(board).to_contain_text("书签到 #1")
            expect(board).to_contain_text("只读")
            # Same authenticated owner, separate interface: the live domain state is authoritative.
            old = c.request.get(origin + BASE).json()
            chat = c.request.post(
                origin + "/api/v1/agent/chat",
                data={"request_id": str(uuid4()), "message": "茶水间改成先审后发"},
            )
            assert chat.ok and "可起草" in chat.json()["reply_text"]
            latest = c.request.get(origin + BASE).json()
            assert latest["policy"]["mode"] == "compose" and latest["scope_token"] != old["scope_token"]
            stale = c.request.post(
                origin + BASE + "/settings", data={"scope_token": old["scope_token"], "policy": old["policy"]}
            )
            assert not stale.ok
            board.get_by_role("button", name="刷新", exact=True).click()
            expect(board).to_contain_text("可起草")
            board.locator("summary").filter(has_text="参与设置").click()
            board.get_by_label("当前角色").select_option("off")
            expect(board).to_contain_text("已暂停")
            expect(board.get_by_label("号主的话题或续帖")).to_have_count(0)
            page.set_viewport_size({"width": 390, "height": 844})
            assert board.evaluate("e=>e.scrollWidth <= e.clientWidth+2")
        finally:
            browser.close()


def test_teahouse_ui(settings, monkeypatch):
    if dist := os.environ.get("TUBER_TEAPROOF_WEB_DIST"):
        path = Path(dist).resolve()
        assert (path / "index.html").is_file()
        monkeypatch.setattr(factory, "_default_web_dist", lambda: path)
    run_browser_studio(settings, monkeypatch, Channel(), check_board, bind=bind_studio)
