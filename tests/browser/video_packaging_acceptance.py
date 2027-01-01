"""Opt-in end-to-end owner workflow: a disposable Studio, real browser, and zero platform writes."""
from playwright.sync_api import expect, sync_playwright

from tests.support.agenda_browser import run_schedule_studio
from tests.support.video_production import script
from tuber_studio.agent.skills.remotion_video import PlanVideoScriptArgs


def test_publication_packaging_in_browser(settings, monkeypatch, tmp_path):
    job = {}
    async def prepare(rt):
        skill = rt.remotion_skill
        skill.renders_root = tmp_path / "renders"
        skill.planner_fn = script
        queued = await skill.plan_video_script(PlanVideoScriptArgs(topic="一张纸的折痕"))
        job["id"] = queued["job_id"]
        async def catalog(_labels, *, cut):
            return {"status": "unavailable", "examined": 0}
        monkeypatch.setattr(rt.campaigns, "public_video_activity_catalog", catalog)

    def check(origin, token):
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge", args=["--disable-background-networking"])
            try:
                context = browser.new_context(viewport={"width": 1366, "height": 900})
                context.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
                page = context.new_page()
                page.goto(origin)
                page.locator("#token").fill(token)
                page.locator("#login-form button").click()
                page.locator("#workspace-sidebar").wait_for()
                page.goto(origin + "/#videos/" + job["id"])
                page.get_by_role("tab", name="成片预览与发布").click()
                panel = page.get_by_role("region", name="投稿前策划")
                panel.get_by_label("观众").select_option("developers")
                panel.get_by_role("button", name="按分镜拟投稿文案").click()
                use = panel.get_by_role("button", name="用这组文案")
                expect(use.first).to_be_visible()
                use.nth(1).click()
                panel.get_by_label("标题（≤80 字）").fill("这道折痕是怎么来的？")
                panel.get_by_label("标签（逗号分隔）").fill("折纸, 折痕")
                with page.expect_response(lambda r: r.url.endswith("/publication-metadata") and r.request.method == "PUT") as response:
                    panel.get_by_role("button", name="保存元数据").click()
                assert response.value.ok, response.value.text()
                page.reload()
                expect(panel.get_by_label("标题（≤80 字）")).to_have_value("这道折痕是怎么来的？")
                expect(panel.get_by_label("标签（逗号分隔）")).to_have_value("折纸, 折痕")
                panel.get_by_role("button", name="查公开活动").click()
                expect(panel.get_by_text("公开目录暂不可读，可在官方活动页手动核对。")).to_be_visible()
            finally:
                browser.close()

    def verify(rt):
        saved = rt.remotion_skill.get_job(job["id"])
        assert saved["title"] == "这道折痕是怎么来的？" and not saved["receipt"]
        assert not rt.campaigns.rows()

    run_schedule_studio(settings, monkeypatch, check, prepare=prepare, verify=verify)
