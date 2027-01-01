"""Exercise the actual Studio scene workbench and its shared responsive canvas."""
import json
import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from tests.support.agenda_browser import run_browser_studio

EXAMINE = """item => {
    const body = item.querySelector('.scene-body');
    const canvas = item.closest('.scene-canvas');
    const box = b => ({top:b.top,bottom:b.bottom,left:b.left,right:b.right});
    const bounds = box(body.getBoundingClientRect());
    const clip = box(canvas.getBoundingClientRect());
    const text = [...body.querySelectorAll('strong, small')].map(el => {
        const range = new Range();
        range.selectNodeContents(el);
        return {text:el.textContent, font:getComputedStyle(el).fontSize,
          box:box(range.getBoundingClientRect())};
    });
    const fits = text.every(t => t.box.top >= Math.max(bounds.top,clip.top)-0.7 &&
        t.box.bottom <= Math.min(bounds.bottom,clip.bottom)+0.7 &&
        t.box.left >= Math.max(bounds.left,clip.left)-0.7 &&
        t.box.right <= Math.min(bounds.right,clip.right)+0.7);
    return {bounds,clip,text,fits,logicalHeight:body.clientHeight};
}"""

def check(origin, token):
    evidence = Path(os.environ["AQUA_TITLE_QA"]) if os.getenv("AQUA_TITLE_QA") else None
    if evidence:
        evidence.mkdir(parents=True,exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge", args=["--disable-background-networking"])
        try:
            context = browser.new_context(viewport={"width":1600,"height":900},service_workers="block")
            context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(origin + "/") else route.abort())
            page = context.new_page()
            page.goto(origin + "/#live-scene")
            page.locator("#token").fill(token)
            page.locator("#login-form button").click()
            page.locator("#workspace-sidebar").wait_for()
            page.goto(origin + "/#live-scene")
            expect(page.locator("#scene-title")).to_be_visible()
            page.locator("#toggle-edit").click()
            page.locator("#scene-title").fill("Aqua · 场景演示")
            page.locator("#scene-background").select_option("ocean")
            page.locator("#canvas-width").fill("1600")
            page.locator("#layers button").first.click()
            page.locator("#save-layout").click()
            expect(page.locator("#save-state")).to_contain_text("布局已保存")
            page.reload()
            expect(page.locator("#scene-title")).to_have_value("Aqua · 场景演示")
            expect(page.locator("#canvas-width")).to_have_value("1600")
            title=page.locator(".scene-canvas .scene-title")
            expect(title.locator("strong")).to_have_text("Aqua · 场景演示")
            results=[]
            for width,height in [(1600,900),(1920,1080),(1440,900),(1280,800),(860,900),(390,844)]:
                page.set_viewport_size({"width":width,"height":height})
                page.evaluate("document.fonts.ready")
                page.wait_for_timeout(180)
                result=title.evaluate(EXAMINE)
                result["viewport"]=[width,height]
                results.append(result)
                if evidence and width==1600:
                    page.locator(".scene-viewport").screenshot(path=evidence/"scene.png",animations="disabled")
            assert all(r["fits"] for r in results), "A real title glyph box extends outside its scene item: "+str(results)
            page.set_viewport_size({"width":1440,"height":900})
            if page.locator("#toggle-edit").get_attribute("aria-pressed") == "false":
                page.locator("#toggle-edit").click()
            page.locator('#layers button[data-id="title"]').click()
            page.locator("#item-height").fill("150")
            expect(page.locator("#item-height")).to_have_value("150")
            page.locator("#save-layout").click()
            expect(page.locator("#save-state")).to_contain_text("布局已保存")
            page.reload()
            expect(title.locator("strong")).to_have_text("Aqua · 场景演示")
            page.wait_for_timeout(180)
            tall=title.evaluate(EXAMINE)
            assert tall["logicalHeight"]==150 and tall["fits"], tall
            tall["viewport"]=[1440,900]
            results.append(tall)
            page.goto(origin+"/#live")
            expect(page.locator("#live-desk")).to_be_visible()
            stage=page.locator("[data-broadcast-stage]")
            expect(stage).to_be_visible()
            ribbon=stage.locator('[data-stage-zone="top-ribbon"]')
            expect(ribbon.get_by_text("Aqua · 场景演示",exact=True)).to_be_visible()
            assert ribbon.get_by_text("Aqua · 场景演示",exact=True).evaluate("""el=>{
                const r=new Range();r.selectNodeContents(el);const t=r.getBoundingClientRect(),b=el.getBoundingClientRect();
                const p=el.closest('[data-stage-zone="top-ribbon"]').getBoundingClientRect();
                return t.top>=Math.max(b.top,p.top)-.7&&t.bottom<=Math.min(b.bottom,p.bottom)+.7&&t.right<=Math.min(b.right,p.right)+.7;
            }""")
            if evidence:
                (evidence/"bounds.json").write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding="utf-8")
            print(json.dumps(results,ensure_ascii=False))
        finally:
            browser.close()

def test_scene_title_is_not_clipped(settings, monkeypatch):
    run_browser_studio(settings, monkeypatch, None, check, live_enabled=True)