"""Local plugin management and optional-package acceptance with real HTTP and browser flows."""

from datetime import date
from importlib.util import find_spec

from playwright.sync_api import expect, sync_playwright

from tests.support.agenda_browser import run_browser_studio
from tests.support.video_production import script
from tuber_studio.agent.skills.remotion_video import PlanVideoScriptArgs
from tuber_studio.core.channel_plugins import BUILTIN_VISUAL_CHANNEL_PROFILES, VISUAL_ALIASES
from tuber_studio.core.observations import ObservationContext


def test_plugin_management_in_browser(settings, monkeypatch, tmp_path):
    installed = find_spec("tuber_studio.plugins.bilibili") is not None
    job = {}

    async def prepare(runtime):
        assert runtime.character["id"] and runtime.daily_memory and runtime.live
        assert runtime.plugins.enabled("channel.owner_chat")
        assert runtime.plugins.enabled("channel.code_video")
        skill = runtime.remotion_skill
        skill.renders_root = tmp_path / "renders"
        skill.planner_fn = script
        queued = await skill.plan_video_script(PlanVideoScriptArgs(topic="一张纸的折痕"))
        job["id"] = queued["job_id"]
        job["character"] = runtime.character["id"], runtime.character["version"]
        job["memory"] = runtime.daily_memory.record_highlight(
            *job["character"], date.today().isoformat(), "comment_anecdote",
            "本地演示", "纸张折痕", "今天演示了折纸", operator_confirmed=True, status="pending_review",
        )

    def check(origin, token):
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge", args=["--disable-background-networking"])
            try:
                context = browser.new_context(viewport={"width": 1366, "height": 900})
                context.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
                page = context.new_page()
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(origin)
                page.locator("#token").fill(token)
                page.locator("#login-form button").click()
                page.locator("#workspace-sidebar").wait_for()
                page.goto(origin + "/#settings")
                page.locator('a[href="#plugins"]').first.click()
                expect(page.get_by_role("heading", name="插件管理")).to_be_visible()
                search = page.get_by_label("搜索插件")
                switch = page.get_by_role("switch", name="哔哩哔哩", exact=True)
                expect(page.get_by_role("switch", name="QQ", exact=True)).to_be_visible()
                badge = page.locator("#top-account-badge")
                if installed:
                    expect(badge).to_be_visible()
                    search.fill("bilibili_sightings")
                    item = page.locator("article").filter(has=page.get_by_text("B 站观看与互动跟进", exact=True)).last
                    item.locator("summary").first.click()
                    field = page.get_by_label("每轮观看摘录数")
                    field.fill("13")
                    with page.expect_response(lambda r: r.request.method == "PATCH") as response:
                        item.get_by_role("button", name="保存配置").click()
                    assert response.value.ok
                    page.reload()
                    search.fill("bilibili_sightings")
                    item.locator("summary").first.click()
                    expect(field).to_have_value("13")
                    switch.click()
                    with page.expect_response(lambda r: r.request.method == "PATCH") as response:
                        page.get_by_role("button", name="确认停用").click()
                    assert response.value.ok
                    expect(switch).to_have_attribute("aria-checked", "false")
                    expect(item.get_by_text("父级已停用", exact=False)).to_be_visible()
                    expect(badge).to_have_count(0)
                else:
                    expect(switch).to_have_count(0)
                    expect(badge).to_have_count(0)
                    search.fill("schema_probe")
                    probe = page.locator("article").filter(has_text="本地表单验证")
                    probe.locator("summary").first.click()
                    page.get_by_label("验证上限").fill("17")
                    with page.expect_response(lambda r: r.request.method == "PATCH") as response:
                        probe.get_by_role("button", name="保存配置").click()
                    assert response.value.ok
                    page.reload()
                    search.fill("schema_probe")
                    probe.locator("summary").first.click()
                    expect(page.get_by_label("验证上限")).to_have_value("17")
                page.goto(origin + "/#accounts")
                expect(page.get_by_role("heading", name="社交渠道账号")).to_be_visible()
                login = page.get_by_role("button", name="扫码登录 B站")
                expect(login).to_have_count(0)
                if installed:
                    page.goto(origin + "/#plugins")
                    switch.click()
                    expect(switch).to_have_attribute("aria-checked", "true")
                    page.goto(origin + "/#accounts")
                    expect(login).to_be_visible()
                    expect(badge).to_be_visible()
                page.goto(origin + "/#videos/" + job["id"])
                expect(page.get_by_role("tab", name="成片预览与发布")).to_be_visible()
                assert not errors, errors
            finally:
                browser.close()

    async def after_restart(runtime):
        assert job["character"] == (runtime.character["id"], runtime.character["version"])
        assert any(item["id"] == job["memory"] for item in runtime.daily_memory.list_highlights(*job["character"]))
        assert runtime.remotion_skill.get_job(job["id"])["status"] == "script_planned"
        registry = runtime.plugins.get_registry("observation")
        assert registry.get_config("schema_probe") == {"limit": 17}
        assert not any("bilibili" in item.id for item in registry.list_meta())
        assert not any("bilibili" in key for key in BUILTIN_VISUAL_CHANNEL_PROFILES)
        assert not any("bilibili" in key for key in VISUAL_ALIASES.values())
        await registry.collect_plugin("schema_probe", ObservationContext())
        assert registry.get("schema_probe").observed == 17

    run_browser_studio(settings, monkeypatch, None, check, live_enabled=True, prepare=prepare)
    if not installed:
        run_browser_studio(settings, monkeypatch, None, lambda *_: None, live_enabled=True, prepare=after_restart)
