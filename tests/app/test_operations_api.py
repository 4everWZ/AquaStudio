"""Authenticated workspace wiring, independent from real platform writes."""

import os

import pytest
from fastapi.testclient import TestClient

from tuber_studio.app import create_app


class ReadOnlyPlatform:
    async def close(self):
        pass


@pytest.mark.skipif(os.getenv("TUBER_TEST_CHROMIUM") != "1", reason="requires a local Chromium browser")
async def test_dynamic_frequency_and_channel_image_permissions_in_browser(settings):
    from playwright.async_api import async_playwright, expect

    from evaluations.agent.creative_browser import server

    app = create_app(settings, ReadOnlyPlatform())
    async with server(app) as origin, async_playwright() as pw:
        browser = await pw.chromium.launch(executable_path=os.getenv("CHROMIUM_EXECUTABLE"))
        try:
            page = await browser.new_page()
            await page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
            await page.goto(origin + "/#dynamic-policy-settings")
            limit = page.get_by_label("24 小时最大尝试次数", exact=False)
            await expect(limit).to_be_enabled()
            await limit.fill("24")
            await page.locator("#dynamic-min-post-interval").fill("0")
            async with page.expect_response(lambda r: r.request.method == "PUT" and r.url.endswith("/api/v1/operations/dynamics/policy")) as saved:
                await page.get_by_role("button", name="保存动态设置").click()
            assert (await saved.value).ok
            await page.reload()
            await expect(limit).to_have_value("24")
            await expect(page.locator("#dynamic-min-post-interval")).to_have_value("0")
            await page.locator('a[data-page="settings"]').click()
            policy_box = page.locator("#illustration-policy")
            await expect(policy_box).to_be_enabled()
            use_memes = policy_box.get_by_label("图库")
            generate_images = policy_box.get_by_label("生图")
            await expect(use_memes).to_be_checked()
            await expect(generate_images).not_to_be_checked()
            async with page.expect_response(lambda r: r.request.method == "PATCH" and r.url.endswith("/api/v1/persona/illustrations/policy")) as img_saved:
                await generate_images.check()
            assert (await img_saved.value).ok
            await page.reload()
            await expect(policy_box.get_by_label("图库")).to_be_checked()
            await expect(policy_box.get_by_label("生图")).to_be_checked()
            assert not app.state.store.one("SELECT 1 FROM dynamic_posts")
        finally:
            await browser.close()


@pytest.mark.skipif(os.getenv("TUBER_TEST_CHROMIUM") != "1", reason="requires a local Chromium browser")
async def test_late_chat_consents_are_independent_from_workbench(settings):
    from playwright.async_api import async_playwright, expect

    from evaluations.agent.creative_browser import server

    app = create_app(settings, ReadOnlyPlatform())
    app.state.runtime.browsing.discovery.remember_account("100")
    async with server(app) as origin, async_playwright() as pw:
        browser = await pw.chromium.launch(executable_path=os.getenv("CHROMIUM_EXECUTABLE"))
        try:
            page = await browser.new_page()
            await page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
            await page.goto(origin + "/#dynamic-policy-settings")
            social = page.get_by_label("允许动态感想使用已核验社交渠道的本人晚聊匿名事实")
            workbench = page.get_by_label("允许动态感想使用工作台私聊的本人晚聊匿名事实")
            await expect(social).not_to_be_checked()
            await expect(workbench).not_to_be_checked()
            await workbench.check()
            async with page.expect_response(lambda r: r.request.method == "PUT" and r.url.endswith("/api/v1/operations/dynamics/policy")) as saved:
                await page.get_by_role("button", name="保存动态设置").click()
            assert (await saved.value).ok
            await page.reload()
            await expect(workbench).to_be_checked()
            await expect(social).not_to_be_checked()
            await workbench.uncheck()
            async with page.expect_response(lambda r: r.request.method == "PUT" and r.url.endswith("/api/v1/operations/dynamics/policy")) as saved:
                await page.get_by_role("button", name="保存动态设置").click()
            assert (await saved.value).ok
            assert not app.state.browsing.dynamics.base_policy()["share_workbench_late_chat_fact"]
        finally:
            await browser.close()


@pytest.mark.skipif(os.getenv("TUBER_TEST_CHROMIUM") != "1", reason="requires local Edge")
def test_dynamic_consent_scope_switch_keeps_both_settings_entries_current(settings, monkeypatch):
    import asyncio
    import threading

    from playwright.sync_api import expect, sync_playwright

    from tests.support.agenda_browser import run_browser_studio
    from tests.support.fake_comment_assignment import Channel, bind_studio

    adapter = Channel()
    api = "/api/v1/operations/dynamics/policy"
    handle = {}

    async def prepare(runtime):
        runtime.browsing.discovery.remember_account(adapter.account)
        await runtime.heartbeat.close()
        handle.update(loop=asyncio.get_running_loop(), runtime=runtime)

    def switch(account):
        changed = threading.Event()

        def commit():
            adapter.account = account
            handle["runtime"].browsing.discovery.remember_account(account)
            changed.set()

        handle["loop"].call_soon_threadsafe(commit)
        assert changed.wait(5)

    def check(origin, token):
        with sync_playwright() as manager:
            browser = manager.chromium.launch(channel="msedge", args=["--disable-background-networking"])
            try:
                page = browser.new_page()
                page.set_default_timeout(14000)
                hold = {"next": False, "pending": None}

                def route(request_route):
                    url = request_route.request.url
                    if not url.startswith(origin + "/"):
                        request_route.abort()
                        return
                    if hold["next"] and url.endswith(api) and request_route.request.method == "GET":
                        hold["next"] = False
                        # Capture the actual old-scope server response, but deliver
                        # it after a subsequent genuine B response.
                        hold["pending"] = (request_route, request_route.fetch())
                        return
                    request_route.continue_()

                page.route("**/*", route)
                page.goto(origin)
                page.locator("#token").fill(token)
                page.locator("#login-form button").click()
                page.locator("#operator-chat-input").wait_for()
                social = page.get_by_label("允许动态感想使用已核验社交渠道的本人晚聊匿名事实")
                workbench = page.get_by_label("允许动态感想使用工作台私聊的本人晚聊匿名事实")
                save = page.locator("#save-dynamic-policy")
                minimum = page.locator("#dynamic-min-post-interval")

                def read():
                    return page.request.get(origin + api).json()

                def change_policy(shown, patch):
                    return page.request.put(origin + api, data=patch | {
                        "consent_scope_token": shown["consent_scope_token"],
                    })

                def refresh(entry):
                    if entry == "dynamics":
                        page.get_by_role("button", name="刷新列表", exact=True).click()
                    else:
                        # This is the existing trusted control-update event used
                        # by the actual application after settings/account changes.
                        page.evaluate("window.dispatchEvent(new CustomEvent('tuber:control-sync',{detail:{domains:['operations']}}))")

                for entry in ("dynamics", "dynamic-policy-settings"):
                    switch("100")
                    assert change_policy(read(), {"share_late_chat_fact": True, "share_workbench_late_chat_fact": True}).ok
                    page.evaluate("(entry) => location.hash=entry", entry)
                    expect(social).to_be_checked()
                    expect(workbench).to_be_checked()
                    old = read()
                    initial = str(old["base"]["min_post_interval_seconds"])
                    minimum.fill(str(int(initial) + 1))
                    expect(save).to_be_enabled()
                    hold["next"] = True
                    refresh(entry)
                    page.wait_for_function("() => true")
                    # Playwright dispatches the captured request while waiting.
                    for _ in range(25):
                        if hold["pending"]:
                            break
                        page.wait_for_timeout(100)
                    assert hold["pending"], "old real policy response was not captured"
                    captured = hold["pending"][1].json()
                    assert captured["base"]["share_late_chat_fact"] and captured["base"]["share_workbench_late_chat_fact"]
                    assert captured["consent_scope_token"] == old["consent_scope_token"]
                    switch("200")
                    with page.expect_response(lambda r: r.url.endswith(api) and r.request.method == "GET") as latest:
                        refresh(entry)
                    payload = latest.value.json()
                    assert not payload["base"]["share_late_chat_fact"] and not payload["base"]["share_workbench_late_chat_fact"]
                    expect(social).not_to_be_checked()
                    expect(workbench).not_to_be_checked()
                    expect(minimum).to_have_value(initial)
                    old_route, old_response = hold["pending"]
                    hold["pending"] = None
                    with page.expect_response(lambda r: r.url.endswith(api) and r.request.method == "GET"):
                        old_route.fulfill(response=old_response)
                    page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
                    expect(social).not_to_be_checked()
                    expect(workbench).not_to_be_checked()
                    assert change_policy(old, {"share_late_chat_fact": True, "share_workbench_late_chat_fact": True}).status == 409
                    assert not read()["base"]["share_late_chat_fact"] and not read()["base"]["share_workbench_late_chat_fact"]
                    # An ordinary field is saved without copying either consent.
                    minimum.fill(str(int(initial) + 2))
                    with page.expect_response(lambda r: r.url.endswith(api) and r.request.method == "PUT") as write:
                        save.click()
                    assert write.value.ok
                    body = write.value.request.post_data_json
                    assert "share_late_chat_fact" not in body and "share_workbench_late_chat_fact" not in body
                    assert not read()["base"]["share_late_chat_fact"] and not read()["base"]["share_workbench_late_chat_fact"]
            finally:
                browser.close()

    run_browser_studio(settings, monkeypatch, adapter, check, prepare=prepare, bind=bind_studio)


def test_dynamic_routes_require_admin_and_overlay_does_not_grant_access(settings, monkeypatch):
    app = create_app(settings, ReadOnlyPlatform())

    async def wait_decision(messages, schema, *, max_tokens):
        return {"action": "wait", "reason": "这次先不发", "content": "", "source_ids": [],
                "next_evaluation_seconds": 1800}

    monkeypatch.setattr(app.state.runtime.operation_llm, "generate_json", wait_decision)
    with TestClient(app) as client:
        for path in ("policy", "posts", "decisions", "memories", "memory-summary", "materials"):
            assert client.get(f"/api/v1/operations/dynamics/{path}").status_code == 401
        assert client.post("/api/v1/operations/dynamics/evaluate").status_code == 401
        assert client.put("/api/v1/operations/dynamics/policy", json={"enabled": True}).status_code == 401
        client.post("/api/v1/system/auth/overlay", json={"token": settings.overlay_token})
        assert client.post("/api/v1/operations/dynamics/posts/1/publish").status_code == 401
        client.post("/api/v1/system/auth/login", json={"token": settings.admin_token})
        assert client.get("/api/v1/operations/dynamics/policy").json()["enabled"] is False
        assert client.get("/api/v1/operations/dynamics/policy").json()["auto_publish"] is True
        summary = client.get("/api/v1/operations/dynamics/memory-summary").json()
        assert summary["max_tokens"] == 2048
        assert summary["valid"] is False and summary["entries"] == []
        assert client.get("/api/v1/operations/dynamics/posts").json() == []
        assert client.get("/api/v1/operations/dynamics/decisions").json() == []
        assert client.get("/api/v1/operations/dynamics/memories").json() == []
        assert client.get("/api/v1/system/status").json()["dynamic_policy"]["enabled"] is False
        result = client.post("/api/v1/operations/dynamics/evaluate").json()
        assert result["action"] == "wait" and result["post_id"] is None
        assert client.get("/api/v1/operations/dynamics/decisions").json()[0]["reason"] == result["reason"]
        assert (
            client.post("/api/v1/operations/dynamics/evaluate", headers={"Origin": "https://other.example"}).status_code
            == 403
        )


def test_dynamic_settings_validate_permissions_and_configured_limits(settings):
    app = create_app(settings, ReadOnlyPlatform())
    with TestClient(app) as client:
        headers = {"Authorization": "Bearer " + settings.admin_token}
        for data in (
            {"enabled": True},
            {"enabled": "true"},
            {"max_posts_per_day": -1},
            {"min_post_interval_seconds": -1},
            {"memory_summary_max_tokens": 0},
            {"memory_summary_max_tokens": True},
            {"sessdata": "must-not-accept"},
        ):
            assert client.put("/api/v1/operations/dynamics/policy", headers=headers, json=data).status_code == 400
        result = client.put(
            "/api/v1/operations/dynamics/policy",
            headers=headers,
            json={"auto_publish": False, "max_posts_per_day": 24, "min_post_interval_seconds": 60, "memory_summary_max_tokens": 5000},
        )
        assert result.status_code == 200 and result.json()["auto_publish"] is False
        assert client.get("/api/v1/operations/dynamics/policy", headers=headers).json()["max_posts_per_day"] == 24
        assert client.get("/api/v1/operations/dynamics/posts?limit=201", headers=headers).status_code == 422
        assert (
            client.put("/api/v1/operations/dynamics/memories/1", headers=headers, json={"public": "yes"}).status_code == 400
        )
        assert (
            client.post(
                "/api/v1/operations/dynamics/posts/1/review",
                headers=headers,
                json={"action": "approve", "source_ids": ["fake"]},
            ).status_code
            == 400
        )
        assert client.post("/api/v1/operations/dynamics/posts/1/publish", headers=headers).status_code == 400


def test_provider_reconfiguration_requires_stopping_autonomous_operations(settings):
    app = create_app(settings, ReadOnlyPlatform())
    # Seed the persisted policy directly; no background platform job is started.
    app.state.store.set("dynamic_policy", {"enabled": True, "auto_publish": False})
    with TestClient(app) as client:
        app.state.runtime.operations.configure(
            {"enabled": True}, account_id="injected-test-account", character=app.state.runtime.character
        )
        response = client.put(
            "/api/v1/system/settings/providers",
            headers={"Authorization": "Bearer " + settings.admin_token},
            json={},
        )
        assert response.status_code == 409
        assert "停止自主运营" in response.json()["message"]
        app.state.runtime.operations.configure({"enabled": False})
        assert app.state.store.get("dynamic_policy")["enabled"]
        assert client.put(
            "/api/v1/system/settings/providers",
            headers={"Authorization": "Bearer " + settings.admin_token},
            json={},
        ).status_code == 200
